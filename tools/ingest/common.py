from __future__ import annotations

import json
import re
from pathlib import Path

import pymupdf

ROOT = Path(__file__).resolve().parents[2]
CACHE = ROOT / "var" / "sources"
MANIFEST = ROOT / "content" / "sources" / "manifest.json"
POOLS = ROOT / "content" / "pools"
OVERRIDES = ROOT / "content" / "sources" / "overrides"

ERA = {"h": "平成", "r": "令和"}
SEASON = {"h": "春期", "a": "秋期"}


def exam_label(exam: str) -> str:
    """'2019r01a' → '令和元年度 秋期'。IPAの出典表記に合わせる。"""
    m = re.fullmatch(r"(\d{4})([hr])(\d{2})([ha])", exam)
    if not m:
        raise ValueError(exam)
    n = int(m[3])
    year = "元" if n == 1 else str(n)
    return f"{ERA[m[2]]}{year}年度 {SEASON[m[4]]}"


def manifest() -> dict:
    return json.loads(MANIFEST.read_text("utf-8"))["documents"]


def open_doc(doc_id: str) -> pymupdf.Document:
    path = CACHE / f"{doc_id}.pdf"
    if not path.exists():
        raise FileNotFoundError(f"{path} がありません。先に python -m tools.ingest.fetch を実行してください")
    return pymupdf.open(path)


def exams() -> list[str]:
    return sorted({k.split("_")[0] for k in manifest()}, reverse=True)


_HEADER = re.compile(r"^\s*(\d+/\d+\s*)?©\d{4}\s*独立行政法人情報処理推進機構\s*$")


def doc_text_lines(doc_id: str) -> list[str]:
    """テキスト層のあるPDF（解答例・採点講評）を行の列で返す。ページ番号と著作権表示の行だけを除く。"""
    lines: list[str] = []
    for page in open_doc(doc_id):
        for raw in page.get_text().splitlines():
            s = raw.strip()
            if not s or _HEADER.match(s) or re.fullmatch(r"\d+/\d+", s):
                continue
            lines.append(s)
    return lines


def join_paragraph(lines: list[str]) -> str:
    """PDFの組版による改行だけを取り除いて連結する（文字は一切変更しない）。"""
    return "".join(lines).strip()


def write_json(path: Path, data) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, ensure_ascii=False, indent=1) + "\n", "utf-8")
