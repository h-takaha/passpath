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
    # 高度試験の他の区分（2026-12-06 追加）。午後Ⅱは SA・PM・SM・AU が論述式、NW・DB・ES が記述式
    **{f"{k}_pm1": (f"ipa-{k}-pm1", "午後Ⅰ", "written") for k in ("sa", "pm", "nw", "es", "sm", "au", "db")},
    **{f"{k}_pm2": (f"ipa-{k}-pm2", "午後Ⅱ", "essay") for k in ("sa", "pm", "sm", "au")},
    **{f"{k}_pm2": (f"ipa-{k}-pm2", "午後Ⅱ", "written") for k in ("nw", "es", "db")},
    "ap_pm": ("ipa-ap-pm", "午後", "written"),       # 応用情報 午後（11問中5問。問1は必須）
}
EXAM_NAMES = {"st": "ITストラテジスト試験", "sc": "情報処理安全確保支援士試験", "koudo": "高度試験共通",
              "sa": "システムアーキテクト試験", "pm": "プロジェクトマネージャ試験", "nw": "ネットワークスペシャリスト試験",
              "es": "エンベデッドシステムスペシャリスト試験", "sm": "ITサービスマネージャ試験",
              "au": "システム監査技術者試験", "db": "データベーススペシャリスト試験", "ap": "応用情報技術者試験"}

# 形式が途中で変わった区分: 区分 → (この回以降, (プール, 区分ラベル, 形式))。
# ES の午後Ⅱは令和5年度秋期から論述式（3問中1問）。それより前は記述式（2問中1問）
PM_CHANGES = {"es_pm2": ("2023r05a", ("ipa-es-pm2-essay", "午後Ⅱ", "essay"))}


def pm_spec(part: str, exam: str) -> tuple[str, str, str]:
    """その回の午後の区分の (プール, 区分ラベル, 形式)。"""
    change = PM_CHANGES.get(part)
    return change[1] if change and exam >= change[0] else PM_PARTS[part]


def pm_pool_names() -> list[str]:
    return [v[0] for v in PM_PARTS.values()] + [c[1][0] for c in PM_CHANGES.values()]


def max_question(part: str) -> int:
    """午後の問番号の最大値。応用情報の午後は問11まで、高度試験・支援士は問4まで。"""
    return 11 if part == "ap_pm" else 4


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
