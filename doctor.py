"""依存・教材・原本PDF・DB・AI経路を点検する（読み取りのみ）。

  .venv\\Scripts\\python.exe doctor.py
"""
from __future__ import annotations

import hashlib
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent
ok = True


def report(name: str, good: bool, detail: str = "") -> None:
    global ok
    ok &= good
    print(f"[{'OK' if good else 'NG'}] {name}{'：' + detail if detail else ''}")


def main() -> int:
    # cp932 のコンソールで表せない文字（OCR由来の詳細など）があっても落ちないようにする
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(errors="replace")
        except AttributeError:
            pass
    report("Python", sys.version_info >= (3, 11), sys.version.split()[0])
    try:
        import fastapi, numpy, pymupdf, uvicorn, yaml  # noqa: F401
        report("依存パッケージ", True, f"fastapi {fastapi.__version__}, pymupdf {pymupdf.VersionBind}")
    except ImportError as e:
        report("依存パッケージ", False, f"{e}（pip install -r requirements.txt）")
        return 1

    sys.path.insert(0, str(ROOT))
    from app.main import load_dotenv
    load_dotenv()
    from app.content.catalog import Catalog
    cat = Catalog()
    generated_pools = {p for p, items in cat.pools.items() if items and all(i["provenance"] == "ai_generated" for i in items)}
    for cid, c in cat.courses.items():
        counts = {s.id: len(cat.subject_items(c, s.id)) for s in c.subjects}
        if all(set(s.pools) <= generated_pools for s in c.subjects):
            # 生成問題だけのコース: 確認済みの問題が無くても起動は妨げない（生成ツールで追加する）
            report(f"コース {cid}", True, json.dumps(counts) + "（生成問題。確認済みのものだけ出題）")
        else:
            report(f"コース {cid}", all(counts.values()), json.dumps(counts))
    unverified = [i for i in cat.items.values() if not i["verified"] and i["provenance"] != "ai_generated"]
    report("教材の検証", not unverified, f"未確認 {len(unverified)} 件（未確認は出題しない）")
    gen = [i for i in cat.items.values() if i["provenance"] == "ai_generated"]
    if gen:
        report("生成問題", True, f"確認済み {sum(i['verified'] for i in gen)}/{len(gen)}（未確認は出題しない）")
    classified = sum(1 for i in cat.items.values() if i.get("field") and i["format"] == "mcq4")
    mcq = sum(1 for i in cat.items.values() if i["format"] == "mcq4")
    report("分野の推定分類", classified == mcq, f"{classified}/{mcq}（python -m tools.ingest.classify）")

    missing, mismatch = [], []
    for doc_id, m in cat.manifest.items():
        p = cat.sources_dir / f"{doc_id}.pdf"
        if not p.exists():
            missing.append(doc_id)
        elif hashlib.sha256(p.read_bytes()).hexdigest() != m["sha256"]:
            mismatch.append(doc_id)
    report("原本PDF", not missing and not mismatch,
           f"{len(cat.manifest) - len(missing)}/{len(cat.manifest)} 取得済み, sha256不一致 {len(mismatch)}"
           + ("（python -m tools.ingest.fetch で取得）" if missing else ""))

    from app.content.reader_materials import ReaderMaterials
    reader = ReaderMaterials()
    invalid = [item_id for item_id in reader.documents if item_id not in cat.items or not reader.path(item_id)]
    report("読者特典PDF", not reader.issues and not invalid,
           f"確認済み {len(reader.documents)} 件, 欠損・不一致 {len(invalid)} 件"
           + (f"（{' / '.join(reader.issues)}）" if reader.issues else ""))

    from app.db import DB_PATH, Database
    try:
        db = Database()
        n = db.one("SELECT COUNT(*) n FROM attempts")["n"]
        report("学習記録DB", True, f"{DB_PATH}（回答 {n} 件）")
    except Exception as e:  # noqa: BLE001
        report("学習記録DB", False, str(e))

    import os
    report("Basic認証", bool(os.getenv("BASIC_AUTH_PASSWORD")), "BASIC_AUTH_PASSWORD が未設定だと /healthz 以外は 401")
    from app.ai.providers import PROVIDERS
    for name, p in PROVIDERS.items():
        a = p.available()
        # AIは任意機能。使えなくても学習は続けられるため、全体の合否には含めない
        print(f"[{'OK' if a['ok'] else '--'}] AI {p.label}：{a['detail']}")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
