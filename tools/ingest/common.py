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
SEASON = {"h": "春期", "a": "秋期", "o": "10月"}  # o: 令和2年度10月試験（春期の中止に伴う実施）
EXAM_RE = r"\d{4}[hr]\d{2}[hao]"  # 2019r01a, 2020r02o

# 午後（記述・論述）の試験区分 → (プール, 区分ラベル, 形式)。問題冊子のファイル名の part に対応する
PM_PARTS = {
    "st_pm1": ("ipa-st-pm1", "午後Ⅰ", "written"),
    "st_pm2": ("ipa-st-pm2", "午後Ⅱ", "essay"),
    "sc_pm1": ("ipa-sc-pm1", "午後Ⅰ", "written"),   # 令和5年度春期まで
    "sc_pm2": ("ipa-sc-pm2", "午後Ⅱ", "written"),   # 令和5年度春期まで（STと違い記述式）
    "sc_pm": ("ipa-sc-pm", "午後", "written"),       # 令和5年度秋期から（4問中2問）
}
EXAM_NAMES = {"st": "ITストラテジスト試験", "sc": "情報処理安全確保支援士試験", "koudo": "高度試験共通"}


def exam_label(exam: str) -> str:
    """'2019r01a' → '令和元年度 秋期'。IPAの出典表記に合わせる。"""
    m = re.fullmatch(r"(\d{4})([hr])(\d{2})([hao])", exam)
    if not m:
        raise ValueError(exam)
    n = int(m[3])
    year = "元" if n == 1 else str(n)
    return f"{ERA[m[2]]}{year}年度 {SEASON[m[4]]}"


def exam_name(part: str, exam: str) -> str:
    """出典表記に使う試験名。支援士試験は平成29年度春期から。それ以前のSCは情報セキュリティスペシャリスト試験。"""
    kind = part.split("_")[0]
    if kind == "sc" and exam < "2017":
        return "情報セキュリティスペシャリスト試験"
    return EXAM_NAMES[kind]


def citation_name(part: str, exam: str) -> str | None:
    """コースの試験名と異なる出典表記が要る回だけ返す（プールの citation_exam_name）。"""
    name = exam_name(part, exam)
    return name if part.startswith("sc_") and name != EXAM_NAMES["sc"] else None


def manifest() -> dict:
    return json.loads(MANIFEST.read_text("utf-8"))["documents"]


def open_doc(doc_id: str) -> pymupdf.Document:
    path = CACHE / f"{doc_id}.pdf"
    if not path.exists():
        raise FileNotFoundError(f"{path} がありません。先に python -m tools.ingest.fetch を実行してください")
    return pymupdf.open(path)


def exams() -> list[str]:
    return sorted({k.split("_")[0] for k in manifest()}, reverse=True)


def targets(argv: list[str], known_parts) -> tuple[list[str], set[str]]:
    """引数を (対象の回, 対象の区分) に分ける。区分（例: sc_pm1）を指定すると、その区分だけを処理する。
    午後を取り込み直すと設問の切り抜き範囲が消えるため、他の資格の回を巻き込まないように使う。"""
    only = {a for a in argv if a in known_parts}
    named = [a for a in argv if a not in only]
    return [e for e in exams() if not named or e in named], only


def parts(exam: str) -> list[str]:
    """その回で台帳に問題冊子がある試験区分（例: st_am2, sc_pm）。"""
    return sorted({k[len(exam) + 1:-3] for k in manifest() if k.startswith(exam + "_") and k.endswith("_qs")})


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
