"""自分で作った図解を、公開図解（app/ai/shared.py）の目録と画像として書き出す。DBは読み取り専用。

公開図解は「AI生成・未確認」として公開する（人は確認しない）。書き出すのは次の条件を満たすものだけ:
- 教材の問題（IPA の公開問題・生成プール）。手元だけの資料（出版社の読者特典など）の問題は含めない
- 教えるメモが、作ったときと同じ検証（公式の正答との突き合わせ）を今も通る
- 画像の実体があり、PNG である
- 取り下げ一覧（--withdrawn）に無い。1行に「問題ID」または「問題ID 種類」（種類は infographic / infographic_elementary）

使い方（稼働 clone で）:
  .venv\\Scripts\\python.exe -m tools.export_shared_infographics --db var\\study.db --images var\\ai_images --out <書き出し先>
書き出し先には index.json と images/ を作り直す（images/ の不要な画像は消す）。
"""
from __future__ import annotations

import argparse
import hashlib
import json
import shutil
import sqlite3
from datetime import datetime, timezone
from pathlib import Path

from app.ai import infographic
from app.ai.shared import FORMAT, IMAGE_RE, KINDS, NOTICE, PROVIDER
from app.content.catalog import Catalog, get_catalog


def _course_for(cat: Catalog, pool: str):
    for course in cat.courses.values():
        if any(pool in s.pools for s in course.subjects):
            return course
    return None


def read_withdrawn(path: Path | None) -> set[tuple[str, str | None]]:
    out: set[tuple[str, str | None]] = set()
    if not path or not path.exists():
        return out
    for line in path.read_text(encoding="utf-8").splitlines():
        parts = line.split("#", 1)[0].split()
        if parts:
            out.add((parts[0], parts[1] if len(parts) > 1 else None))
    return out


def collect(db_path: Path, image_dir: Path, cat: Catalog, withdrawn: set) -> tuple[dict, dict, list[str]]:
    """(items, files, skipped)。files は 公開名 → 手元の画像パス。"""
    with sqlite3.connect(db_path.resolve().as_uri() + "?mode=ro", uri=True) as conn:
        conn.row_factory = sqlite3.Row
        rows = conn.execute("SELECT item_id, key, content, provider, model, created_at FROM ai_cache "
                            f"WHERE key IN ({','.join('?' * len(KINDS))}) ORDER BY created_at DESC, id DESC",
                            list(KINDS)).fetchall()
    items: dict = {}
    files: dict = {}
    skipped: list[str] = []
    for r in rows:
        kind = KINDS[r["key"]]
        iid = r["item_id"]
        if kind in items.get(iid, {}):
            continue  # 新しいものを優先（古い版の図解は出さない）
        if (iid, None) in withdrawn or (iid, kind) in withdrawn:
            skipped.append(f"{iid} {kind}: 取り下げ")
            continue
        item = cat.items.get(iid)
        if not item:
            skipped.append(f"{iid} {kind}: 教材に無い問題")
            continue
        if r["provider"] == PROVIDER:
            continue  # 公開図解から取ったものは書き出さない（自分で作ったものだけ）
        try:
            data = json.loads(r["content"])
            memo = infographic.normalize_for(item, json.dumps(data.get("memo"), ensure_ascii=False))
            name = data.get("image")
            path = image_dir / str(name)
            png = path.read_bytes()
        except (ValueError, TypeError, AttributeError, OSError) as e:
            skipped.append(f"{iid} {kind}: {str(e)[:60]}")
            continue
        digest = hashlib.sha256(png).hexdigest()
        if not png.startswith(b"\x89PNG\r\n\x1a\n") or name != digest[:24] + ".png":
            skipped.append(f"{iid} {kind}: 画像が PNG でないか名前が中身と合わない")
            continue
        course = _course_for(cat, item["pool"])
        rel = f"images/{name}"
        assert IMAGE_RE.fullmatch(rel)
        items.setdefault(iid, {})[kind] = {
            "image": rel, "sha256": digest, "bytes": len(png), "memo": memo,
            "model": r["model"] or "", "created_at": r["created_at"],
            "citation": cat.citation(course, item) if course else iid,
        }
        files[name] = path
    return items, files, skipped


def write(out: Path, items: dict, files: dict) -> None:
    images = out / "images"
    images.mkdir(parents=True, exist_ok=True)
    for name, src in files.items():
        dst = images / name
        if not dst.exists() or dst.stat().st_size != src.stat().st_size:
            shutil.copyfile(src, dst)
    for old in images.glob("*.png"):
        if old.name not in files:
            old.unlink()  # 取り下げた・古くなった画像は公開先からも消す
    index = {"format": FORMAT, "generated_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
             "notice": NOTICE, "provenance": "AI生成・未確認（passpath の利用者が Codex で作成）",
             "items": {k: items[k] for k in sorted(items)}}
    tmp = out / "index.json.part"
    tmp.write_text(json.dumps(index, ensure_ascii=False, indent=1), encoding="utf-8")
    tmp.replace(out / "index.json")


def main(argv=None) -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--db", type=Path, default=Path("var/study.db"))
    ap.add_argument("--images", type=Path, default=Path("var/ai_images"))
    ap.add_argument("--out", type=Path, required=True)
    ap.add_argument("--withdrawn", type=Path, help="取り下げ一覧（無ければ全部）")
    args = ap.parse_args(argv)
    items, files, skipped = collect(args.db, args.images, get_catalog(), read_withdrawn(args.withdrawn))
    write(args.out, items, files)
    n = sum(len(v) for v in items.values())
    size = sum(p.stat().st_size for p in files.values())
    print(f"書き出し: 問題 {len(items)} ／ 図解 {n} ／ 画像 {size / 1e9:.2f} GB → {args.out}")
    if skipped:
        print(f"除外 {len(skipped)} 件:")
        for s in skipped[:30]:
            print("  " + s)


if __name__ == "__main__":
    main()
