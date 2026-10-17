"""翔泳社ST読者特典を原本のまま取り込み、対応を目視確認して有効にする。

  python -m tools.ingest.reader_materials <folder> --review-dir var/reader-review
  python -m tools.ingest.reader_materials --record-review var/reader-review/candidate.json

PDF・索引・確認シートはすべてgit管理外。公式教材は書き換えない。
"""
from __future__ import annotations

import argparse
import hashlib
import json
import re
from datetime import datetime, timezone
from pathlib import Path
from uuid import uuid4

import pymupdf

from app.content.catalog import Catalog
from app.content.reader_materials import default_root, index_hash

NAME = re.compile(r"ST_([HR])(\d{2})_pm([12])_Q([1-4])_A_webt?\.pdf", re.I)
EDITION = "ITストラテジスト 2026～2027年版"


def write_json(path: Path, data: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_name(f".{path.name}.{uuid4().hex}.tmp")
    temp.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", "utf-8")
    temp.replace(path)


def item_for_name(name: str, cat: Catalog) -> dict:
    m = NAME.fullmatch(name)
    if not m:
        raise ValueError(f"対応を判定できないファイル名: {name}")
    era, year, part, question = m.groups()
    year_no = int(year)
    year_ad = (1988 if era.upper() == "H" else 2018) + year_no
    exam = f"{year_ad}{era.lower()}{year}{'a' if year_ad <= 2019 else 'h'}"
    item_id = f"ipa:{exam}:st:pm{part}:q{question}"
    item = cat.items.get(item_id)
    if not item or not item["verified"]:
        raise ValueError(f"確認済みの過去問がありません: {name} → {item_id}")
    return item


def import_folder(source: Path, root: Path, review_dir: Path, cat: Catalog) -> dict:
    files = sorted(p for p in source.iterdir() if p.is_file() and p.suffix.lower() == ".pdf")
    if not files:
        raise ValueError("PDFがありません")
    index = root / "index.json"
    old = json.loads(index.read_text("utf-8")) if index.exists() else {"version": 1, "documents": {}}
    docs = dict(old["documents"])
    incoming = {}
    seen = set()
    for path in files:
        item = item_for_name(path.name, cat)
        item_id = item["id"]
        if item_id in seen:
            raise ValueError(f"同じ問題への重複資料: {path.name}")
        seen.add(item_id)
        data = path.read_bytes()
        digest = hashlib.sha256(data).hexdigest()
        if item_id in docs and docs[item_id]["sha256"] != digest:
            raise ValueError(f"取り込み済み資料と内容が異なります（上書きしません）: {path.name}")
        with pymupdf.open(stream=data, filetype="pdf") as pdf:
            if pdf.needs_pass or not 1 <= len(pdf) <= 200:
                raise ValueError(f"読めないPDF: {path.name}")
            # 全ページを走査して破損を検出。抽出テキストを教材へは保存しない。
            for page in pdf:
                page.get_text()
            pages = len(pdf)
        docs[item_id] = {"file": digest + ".pdf", "sha256": digest, "pages": pages,
                         "original_name": path.name, "publisher": "翔泳社", "edition": EDITION,
                         "type": "解答・解説", "exam": item["exam"], "part": item["part"], "no": item["no"],
                         "mapping": "filename-and-visual-first-page"}
        incoming[digest + ".pdf"] = data
    root.mkdir(parents=True, exist_ok=True)
    for filename, data in incoming.items():
        target = root / filename
        if target.exists():
            if target.read_bytes() != data:
                raise ValueError(f"保管済みPDFが破損しています（上書きしません）: {filename}")
        else:
            target.write_bytes(data)
    result = {"version": 1, "documents": docs}
    if old.get("review", {}).get("index_sha256") == index_hash(docs):
        result["review"] = old["review"]
    write_json(index, result)
    make_sheets(root, docs, review_dir, cat)
    return result


def make_sheets(root: Path, docs: dict, out: Path, cat: Catalog) -> None:
    """各PDFの先頭1/3と、ファイル名・対応先を並べたPNG（10件ずつ）。"""
    out.mkdir(parents=True, exist_ok=True)
    entries = sorted(docs.items())
    sheets = []
    for start in range(0, len(entries), 10):
        with pymupdf.open() as sheet:
            canvas = sheet.new_page(width=1000, height=1400)
            for i, (item_id, entry) in enumerate(entries[start:start + 10]):
                x, y = (i % 2) * 500, (i // 2) * 280
                item = cat.items[item_id]
                canvas.insert_text((x + 8, y + 12), entry["original_name"], fontsize=9)
                canvas.insert_text((x + 8, y + 26), f"{item['exam_label']} {item['part_label']} 問{item['no']} / {entry['pages']}p",
                                   fontsize=10, fontname="japan", color=(0.7, 0, 0))
                with pymupdf.open(root / entry["file"]) as pdf:
                    page = pdf[0]
                    clip = pymupdf.Rect(0, 0, page.rect.width, page.rect.height * .37)
                    pix = page.get_pixmap(clip=clip, dpi=110, alpha=False)
                    canvas.insert_image(pymupdf.Rect(x + 8, y + 32, x + 492, y + 274), pixmap=pix)
            path = out / f"mapping-{start // 10 + 1:02}.png"
            canvas.get_pixmap(dpi=100).save(path)
            sheets.append({"file": path.name, "sha256": hashlib.sha256(path.read_bytes()).hexdigest()})
    write_json(out / "candidate.json", {"index_sha256": index_hash(docs), "sheets": sheets})


def record_review(root: Path, candidate: Path) -> dict:
    data = json.loads((root / "index.json").read_text("utf-8"))
    review = json.loads(candidate.read_text("utf-8"))
    if review["index_sha256"] != index_hash(data["documents"]):
        raise ValueError("確認シートと索引が一致しません。再生成して目視確認してください")
    for sheet in review["sheets"]:
        if Path(sheet["file"]).name != sheet["file"]:
            raise ValueError("不正な確認シート名")
        if hashlib.sha256((candidate.parent / sheet["file"]).read_bytes()).hexdigest() != sheet["sha256"]:
            raise ValueError("確認シートが変更されています")
    if not review["sheets"]:
        raise ValueError("確認シートがありません")
    for entry in data["documents"].values():
        if entry["file"] != entry["sha256"] + ".pdf" or not re.fullmatch(r"[0-9a-f]{64}\.pdf", entry["file"]):
            raise ValueError("不正なPDF名")
        path = root / entry["file"]
        if path.resolve().parent != root.resolve() or hashlib.sha256(path.read_bytes()).hexdigest() != entry["sha256"]:
            raise ValueError("原本PDFとハッシュが一致しません")
    data["review"] = {"method": "visual-first-page-contact-sheets", "index_sha256": review["index_sha256"],
                      "reviewed_at": datetime.now(timezone.utc).isoformat()}
    write_json(root / "index.json", data)
    return data


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("folder", nargs="?", type=Path)
    parser.add_argument("--root", type=Path, default=default_root())
    parser.add_argument("--review-dir", type=Path, default=Path("var/reader-review"))
    parser.add_argument("--record-review", type=Path, metavar="CANDIDATE")
    args = parser.parse_args()
    if args.record_review:
        result = record_review(args.root, args.record_review)
        print(f"目視確認を記録: {len(result['documents'])}件")
    elif args.folder:
        result = import_folder(args.folder, args.root, args.review_dir, Catalog())
        print(f"取り込み: {len(result['documents'])}件。{args.review_dir} の全シートを確認後 --record-review で有効化")
    else:
        parser.error("folder または --record-review を指定してください")


if __name__ == "__main__":
    main()
