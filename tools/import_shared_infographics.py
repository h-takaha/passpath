"""公開図解（app/ai/shared.py）を、解く前にまとめて手元へ取り込む。取り込んだ後はオフラインでも出せる。

ふだんは問題に答えたときに1枚ずつ取り込むが、このコマンドは目録にある図解を先に全部（または資格ごとに）取り込む。
取り込み方は画面から取り込むときと同じ（shared.lookup）:
- 画像は目録の sha256 と一致し、PNG であるものだけ保存する
- 教えるメモは、作ったときと同じ検証（公式の正答との突き合わせ）を通るものだけ使う
- 自分で作った図解がある問題、利用者が削除した公開図解は取り込まない
- 取り込み済みのものは取り直さない。公開元で取り下げ・差し替えられたものは手元から消す（差し替えは新しい方を取り込む）

使い方:
  .venv\\Scripts\\python.exe -m tools.import_shared_infographics            # 目録の全部
  .venv\\Scripts\\python.exe -m tools.import_shared_infographics --course ipa-sc --dry-run
公開先は環境変数 PASSPATH_SHARED_INFOGRAPHICS_URL（.env でも可）か --url。DB と画像の置き場は画面と同じ（STUDY_DB・STUDY_AI_IMAGES）。
途中で止めても、もう一度実行すれば残りから続く。
"""
from __future__ import annotations

import argparse
import os
import sys
from pathlib import Path

from app.ai import service, shared
from app.content.catalog import Catalog, get_catalog
from app.db import ROOT, Database


def _course_pools(cat: Catalog, course: str | None) -> set[str] | None:
    if not course:
        return None
    if course not in cat.courses:
        raise SystemExit(f"資格が見つかりません: {course}（{', '.join(sorted(cat.courses))}）")
    return {p for s in cat.courses[course].subjects for p in s.pools}


def plan(db: Database, cat: Catalog, index: dict, pools: set[str] | None, sync: bool = True) -> tuple[list, dict]:
    """(取り込む (item, cache_key, bytes) の一覧, 数えた結果)。sync=False なら手元を変えずに数えるだけ。"""
    keys = {kind: key for key, kind in shared.KINDS.items()}
    todo, counts = [], {"own": 0, "already": 0, "dismissed": 0, "not_in_content": 0}
    for iid, kinds in index["items"].items():
        item = cat.items.get(iid)
        if not item:
            counts["not_in_content"] += len(kinds)
            continue
        if pools is not None and item["pool"] not in pools:
            continue
        for kind, entry in kinds.items():
            key = keys.get(kind)
            if not key or not isinstance(entry, dict):
                continue
            if sync:
                service._drop_withdrawn_shared(db, item, key)  # 差し替えられた古い版を消す
            have = service.cache_lookup(db, iid, key)
            if have and have["provider"] != shared.PROVIDER:
                counts["own"] += 1
            elif have:
                counts["already"] += 1
            elif db.one("SELECT 1 FROM ai_cache WHERE item_id=? AND key=?", (iid, shared.dismiss_key(key))):
                counts["dismissed"] += 1
            else:
                todo.append((item, key, int(entry.get("bytes") or 0)))
    return todo, counts


def drop_withdrawn(db: Database, cat: Catalog, index: dict) -> int:
    """目録から消えた公開図解を、手元の保存と会話から消す。"""
    rows = db.q("SELECT DISTINCT item_id, key FROM ai_cache WHERE provider=?", (shared.PROVIDER,))
    n = 0
    for r in rows:
        kind = shared.KINDS.get(r["key"])
        if kind and kind not in (index["items"].get(r["item_id"]) or {}):
            service._drop_withdrawn_shared(db, cat.items.get(r["item_id"]), r["key"])
            n += 1
    return n


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--url", help="公開先（既定は PASSPATH_SHARED_INFOGRAPHICS_URL）")
    ap.add_argument("--db", type=Path, help="既定は STUDY_DB（var\\study.db）")
    ap.add_argument("--images", type=Path, help="既定は STUDY_AI_IMAGES（var\\ai_images）")
    ap.add_argument("--course", help="この資格の問題だけ（例: ipa-sc）")
    ap.add_argument("--dry-run", action="store_true", help="取り込む枚数と容量を数えるだけ")
    args = ap.parse_args(argv)

    from app.main import load_dotenv
    load_dotenv()
    if args.url:
        os.environ["PASSPATH_SHARED_INFOGRAPHICS_URL"] = args.url
    url = shared.base_url()
    if not url:
        print("公開先が設定されていません。PASSPATH_SHARED_INFOGRAPHICS_URL（.env）か --url を指定してください。")
        return 2
    db_path = args.db or Path(os.environ.get("STUDY_DB", ROOT / "var" / "study.db"))
    images = args.images or Path(os.environ.get("STUDY_AI_IMAGES", ROOT / "var" / "ai_images"))
    service.AI_IMAGES = images
    cat = get_catalog()
    pools = _course_pools(cat, args.course)
    index = shared._index(url)
    if index is None:
        print(f"公開先の目録を読めませんでした: {url}/index.json")
        return 1

    db = Database(db_path)
    removed = 0 if args.dry_run else drop_withdrawn(db, cat, index)
    todo, counts = plan(db, cat, index, pools, sync=not args.dry_run)
    size = sum(b for _, _, b in todo)
    print(f"公開先: {url}（目録 {index.get('generated_at', '?')}、{len(index['items'])}問）")
    print(f"取り込む {len(todo)}枚（約{size / 1024 / 1024:.0f}MB）／自分の図解あり {counts['own']}／取り込み済み {counts['already']}"
          f"／削除済み {counts['dismissed']}／教材に無い {counts['not_in_content']}"
          + ("" if args.dry_run else f"／取り下げを反映 {removed}"))
    if args.dry_run or not todo:
        return 0

    ok, ng = 0, []
    for n, (item, key, _) in enumerate(todo, 1):
        if shared.lookup(db, item, key, images):
            ok += 1
        else:
            ng.append(f"{item['id']} {shared.KINDS[key]}")
        if n % 50 == 0 or n == len(todo):
            print(f"  {n}/{len(todo)}（取り込み {ok}、取り込めない {len(ng)}）", flush=True)
    for line in ng[:20]:
        print(f"  取り込めない: {line}")
    if ng:
        print("取り込めないものは、使わずに飛ばしました（画像の照合や正答の検証に通らない・公開先に届かない）。"
              "もう一度実行すると、残りだけ取り直します。")
    return 0 if not ng else 1


if __name__ == "__main__":
    sys.exit(main())
