"""既存のStudy APIで未生成の図解を順番に作る。DBは読み取り専用。

既定は四択の全科目。--subject で記述式（科目B）も指定できる（記述は答案に依らない図解なので、提出済みの問題も対象）。
"""
from __future__ import annotations

import argparse
import json
import sqlite3
import time
from pathlib import Path

import httpx

from app.ai.saved_images import IMAGE_KEYS, image_exists
from app.content.catalog import Catalog


def snapshot(db_path: Path, image_dir: Path, course: str):
    with sqlite3.connect(db_path.resolve().as_uri() + "?mode=ro", uri=True) as conn:
        conn.row_factory = sqlite3.Row
        ready = {r["item_id"] for r in conn.execute(
            "SELECT item_id,content FROM ai_cache WHERE key IN (?,?)", IMAGE_KEYS)
            if image_exists(r["content"], image_dir)}
        answered = {r[0] for r in conn.execute("SELECT DISTINCT item_id FROM attempts WHERE course=?", (course,))}
        answered.update(r[0] for r in conn.execute(
            "SELECT item_id FROM item_state WHERE course=? AND attempts>0", (course,)))
    return ready, answered


def candidates(cat, course_id, ready, answered, subjects=None):
    course = cat.courses[course_id]
    pools = {s.id: sorted((i for i in cat.subject_items(course, s.id)
                          if i["id"] not in ready and (s.module == "written" or i["id"] not in answered)),
                         key=lambda i: (-int(i["exam"][:4]), i["no"]))
             for s in course.subjects
             if (s.module == "mcq" and not subjects) or (subjects and s.id in subjects and s.module in ("mcq", "written"))}
    out = []
    while any(pools.values()):
        for sid in sorted(pools, key=lambda s: (s != "A2", s)):
            for _ in range(2 if sid == "A2" else 1):
                if pools[sid]:
                    out.append(pools[sid].pop(0)["id"])
    return out


def credentials(path):
    env = {}
    for line in path.read_text("utf-8-sig").splitlines():
        if "=" in line and not line.lstrip().startswith("#"):
            k, v = line.split("=", 1)
            env[k.strip()] = v.strip().strip("\"'")
    return env.get("BASIC_AUTH_USER", "admin"), env["BASIC_AUTH_PASSWORD"]


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--db", type=Path, required=True, help="対象サーバーのDB（読み取り専用）")
    p.add_argument("--images", type=Path, required=True)
    p.add_argument("--url", default="http://127.0.0.1:8118")
    p.add_argument("--env-file", type=Path)
    p.add_argument("--course", default="ipa-st")
    p.add_argument("--subject", action="append", help="対象の科目ID（例 A2、記述式の B）。複数指定可。未指定なら四択の全科目")
    p.add_argument("--limit", type=int, default=50)
    p.add_argument("--report", type=Path, default=Path("var/infographic-batch.json"))
    p.add_argument("--resume", action="store_true", help="reportに保存した同じ問題列を再開する")
    p.add_argument("--run", action="store_true", help="未指定なら対象確認だけ。ChatGPTの利用枠を消費")
    a = p.parse_args()
    if a.limit < 1:
        p.error("--limit must be positive")
    ready, answered = snapshot(a.db, a.images, a.course)
    cat = Catalog()
    items = candidates(cat, a.course, ready, answered, a.subject)[:a.limit]
    report = {"url": a.url, "course": a.course, "ready_before": len(ready), "items": items,
              "completed": [], "skipped": [], "status": "preview"}
    if a.resume:
        report = json.loads(a.report.read_text("utf-8"))
        if report["url"] != a.url or report["course"] != a.course:
            p.error("再開するreportのサーバー・コースが一致しません")
        items = report["items"]

    def save():
        a.report.parent.mkdir(parents=True, exist_ok=True)
        a.report.write_text(json.dumps(report, ensure_ascii=False, indent=2), "utf-8")

    save()
    print(json.dumps(report, ensure_ascii=False), flush=True)
    if not a.run:
        return
    if not a.env_file:
        p.error("--run requires --env-file")
    report["status"] = "running"
    save()
    try:
        with httpx.Client(base_url=a.url, auth=credentials(a.env_file), timeout=40) as client:
            for iid in items:
                if iid in report["completed"] or iid in report["skipped"]:
                    continue
                # 途中に画面から生成された問題は、再度の依頼を送らずに除外する。
                ready, _ = snapshot(a.db, a.images, a.course)
                if iid in ready:
                    report["skipped"].append(iid)
                    save()
                    continue
                kind = "written" if cat.items[iid]["format"] == "written" else "mcq"
                thread = f"{a.course}:{iid}:{kind}"
                def messages():
                    r = client.get("/api/ai/thread", params={"thread": thread})
                    r.raise_for_status()
                    return [m for m in r.json()["messages"] if m.get("quick") == "infographic"
                            and m["role"] == "assistant"]
                existing = [m for m in messages() if m["status"] == "pending"]
                if existing:
                    mid = existing[-1]["id"]
                else:
                    # POST失敗時は自動再送しない。次の実行で同じthreadの状態を確認する。
                    r = client.post("/api/ai/ask", json={"course": a.course, "item_id": iid,
                                    "kind": kind, "quick": "infographic", "provider": "codex"})
                    r.raise_for_status()
                    mid = r.json()["message_id"]
                report["current"] = {"item_id": iid, "message_id": mid}
                save()
                print(f"submitted {iid} message={mid}", flush=True)
                deadline = time.monotonic() + 2400
                heartbeat = 0
                while True:
                    m = next((m for m in messages() if m["id"] == mid), None)
                    if m and m["status"] == "error":
                        raise RuntimeError(m.get("error") or "generation failed")
                    if m and m["status"] == "done":
                        if not image_exists(m["text"], a.images):
                            data = json.loads(m["text"])
                            raise RuntimeError("応答が完了したが図解画像が保存されていません: "
                                               + str(data.get("image_error") or "画像欠損"))
                        report["completed"].append(iid)
                        save()
                        print(f"completed {len(report['completed'])}/{len(items)} {iid}", flush=True)
                        break
                    if time.monotonic() >= deadline:
                        raise RuntimeError("待機上限。再送せず同じmessage_idを確認してください")
                    if time.monotonic() >= heartbeat:
                        print(f"waiting {iid} completed={len(report['completed'])}/{len(items)}", flush=True)
                        heartbeat = time.monotonic() + 60
                    time.sleep(10)
        report["status"] = "done"
    except Exception as e:
        report["status"], report["error"] = "stopped", str(e)
        raise
    finally:
        save()


if __name__ == "__main__":
    main()
