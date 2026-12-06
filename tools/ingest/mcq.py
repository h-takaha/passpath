"""四肢択一（午前Ⅰ・午前Ⅱ）の取込み。

問題冊子は画像のみのPDFなので、OCRで「問N」の見出し位置を求めて問題ごとの切り抜き範囲（ページと矩形）
を決める。画面にはこの範囲を原本PDFから直接描画して出すため、問題文・選択肢は原本そのものになる。
正答は解答例PDFのテキスト層（無ければ目視転記の override）から読み、問番号で突合する。
"""
from __future__ import annotations

import hashlib
import json
import re
import sys
from dataclasses import dataclass

import yaml

from .common import (EXAM_NAMES, OVERRIDES, POOLS, citation_name, doc_text_lines, exam_label, exams, manifest, open_doc,
                     parts, targets, write_json)
from .ocr import Line, ocr_page

PARTS = {
    # part: (pool, 問題数, 区分ラベル, 試験名)
    "st_am2": ("ipa-st-am2", 25, "午前Ⅱ", "ITストラテジスト試験"),
    "koudo_am1": ("ipa-koudo-am1", 30, "午前Ⅰ", "高度試験共通"),
    "sc_am2": ("ipa-sc-am2", 25, "午前Ⅱ", "情報処理安全確保支援士試験"),
    **{f"{k}_am2": (f"ipa-{k}-am2", 25, "午前Ⅱ", EXAM_NAMES[k]) for k in ("sa", "pm", "nw", "es", "sm", "au", "db")},
    "ap_am": ("ipa-ap-am", 80, "午前", "応用情報技術者試験"),
}


def mcq_parts(exam: str, only: set[str] | None = None) -> list[str]:
    """その回で台帳にある四択の区分（PARTS の順）。only を渡すとその区分だけ。"""
    have = set(parts(exam))
    return [p for p in PARTS if p in have and (not only or p in only)]
CHOICES = "アイウエ"
_DIGIT_FIX = str.maketrans({"O": "0", "o": "0", "l": "1", "I": "1", "|": "1", "１": "1", "２": "2", "３": "3",
                            "４": "4", "５": "5", "６": "6", "７": "7", "８": "8", "９": "9", "０": "0"})
_DIGITS = set("0123456789")


@dataclass
class Head:
    no: int
    page: int
    y: float
    inferred: bool


REVIEW = OVERRIDES / "segmentation_review.yaml"


def regions_hash(items: list[dict]) -> str:
    payload = json.dumps([[i["no"], i["regions"]] for i in items], sort_keys=True)
    return hashlib.sha256(payload.encode()).hexdigest()[:16]


def reviewed_hash(exam: str, part: str) -> str | None:
    if not REVIEW.exists():
        return None
    return (yaml.safe_load(REVIEW.read_text("utf-8")).get("regions_sha256") or {}).get(f"{exam}_{part}")


HEADS = OVERRIDES / "mcq_heads.yaml"


def _manual(exam: str, part: str) -> dict:
    if not HEADS.exists():
        return {}
    return (yaml.safe_load(HEADS.read_text("utf-8")).get("heads") or {}).get(f"{exam}_{part}") or {}


def manual_heads(exam: str, part: str) -> list[tuple]:
    """OCRが見出しを読めない問の位置（原本を目視して記録）を、見出しの候補と同じ形で返す。"""
    return [(v["page"], float(v["y"]), {int(n)}, f"問{n}（目視）") for n, v in _manual(exam, part).items()]


def manual_heads_nos(exam: str, part: str) -> list[int]:
    return [int(n) for n in _manual(exam, part)]


def answer_note(doc_id: str) -> str:
    """正答表の末尾の注記（「（注） 誤りにより問題として成立しない。」）。"""
    notes = [s for s in doc_text_lines(doc_id) if s.startswith("（注）") and len(s) > 4]
    return notes[-1].removeprefix("（注）").strip().rstrip("。") if notes else "正解の欄に注記あり"


def parse_answers(doc_id: str, expected: int) -> tuple[list[str | None], str]:
    ov = OVERRIDES / f"{doc_id}.yaml"
    if ov.exists():
        return list(yaml.safe_load(ov.read_text("utf-8"))["answers"]), "manual-transcription"
    text = "\n".join(doc_text_lines(doc_id))
    pairs = re.findall(r"問\s*(\d+)\s*\n?\s*([アイウエ])", text)
    answers: dict[int, str | None] = {}
    # 正解の欄が「（注）」の問は、IPAが正解なしとした問（例: 平成28年度春期 PM 午前Ⅱ 問2「誤りにより問題として
    # 成立しない」）。正答を None にして取り込み、出題しない
    for no in re.findall(r"問\s*(\d+)\s*\n\s*（注）", text):
        answers[int(no)] = None
    for no, ans in pairs:
        n = int(no)
        if n in answers and answers[n] != ans:
            raise ValueError(f"{doc_id}: 問{n} の正答が重複して異なる")
        answers[n] = ans
    if sorted(answers) != list(range(1, expected + 1)):
        raise ValueError(f"{doc_id}: 正答表の問番号が 1..{expected} と一致しない: {sorted(answers)}")
    return [answers[i] for i in range(1, expected + 1)], "pdf-text"


def _options(text: str) -> set[int]:
    """見出し行「問…」から、ありうる問番号の候補を返す。

    OCRは「問18」を「問1 8」、「問10」を「問1の」と読むことがある一方、「問4 2次元配列」のように
    本文の数字が続くこともある。曖昧な場合は両方を候補にし、どれを採るかは並び順で決める。
    """
    t = text[1:].lstrip().translate(_DIGIT_FIX)
    if not t or t[0] not in _DIGITS:
        return set()
    d1 = int(t[0])
    rest = t[1:]
    if rest[:1] in _DIGITS:  # 空白なしで連続 → 2桁で確定
        return {d1 * 10 + int(rest[0])}
    opts = {d1}
    if rest[:1] == "の":
        opts.add(d1 * 10)
    elif rest[:1] == " " and rest[1:2] in _DIGITS:
        opts.add(d1 * 10 + int(rest[1]))
    return {o for o in opts if o >= 1}


def collect_candidates(pages: list[list[Line]], width: float) -> list[tuple]:
    cands = []  # (page, y, options, text)
    for pi, lines in enumerate(pages):
        for ln in lines:
            if ln.x0 > width * 0.3 or not ln.text.startswith("問") or ln.text.startswith("問題"):
                continue
            cands.append((pi, ln.y0, _options(ln.text), ln.text[:10]))
    return cands


def find_heads(cands: list[tuple], expected: int) -> tuple[list[Head], list[str]]:
    """「問N」見出しを、番号と出現順の両方が整合するものだけ採用する。

    1) 各行の番号候補から、出現順に番号が狭義単調増加する最長の列をDPで選ぶ。
    2) 欠けた番号は、前後の見出しの間にある未使用の候補が1つだけなら補完として採る（issueに記録）。
    """
    nodes = [(i, n) for i, c in enumerate(cands) for n in sorted(c[2]) if 1 <= n <= expected]
    best: dict[tuple, tuple[int, tuple | None]] = {}
    for node in nodes:
        i, n = node
        prev = max(((best[q][0], q) for q in best if q[0] < i and q[1] < n), default=(0, None))
        best[node] = (prev[0] + 1, prev[1])
    chain = []
    node = max(best, key=lambda q: best[q][0], default=None)
    while node:
        chain.append(node)
        node = best[node][1]
    by_no = {n: cands[i] for i, n in chain}
    used = {i for i, _ in chain}
    issues: list[str] = []
    for n in range(1, expected + 1):
        if n in by_no:
            continue
        lower = [c for k, c in by_no.items() if k < n]
        upper = [c for k, c in by_no.items() if k > n]
        lo = max(((c[0], c[1]) for c in lower), default=(-1, -1))
        hi = min(((c[0], c[1]) for c in upper), default=(10**6, 0))
        between = [c for i, c in enumerate(cands) if i not in used and lo < (c[0], c[1]) < hi]
        if len(between) == 1:
            by_no[n] = between[0]
            issues.append(f"問{n}: 見出し番号をOCRが「{between[0][3]}」と読んだため前後の位置から補完")
    heads = [Head(n, c[0], c[1], n not in dict((nn, 0) for _, nn in chain)) for n, c in sorted(by_no.items())]
    return heads, issues


def build_regions(heads: list[Head], pages: list[list[Line]], height: float, width: float):
    """各問の切り抜き範囲を返す。次の問の見出しまで（ページを跨ぐ場合は次ページの先頭部分も含む）。"""
    foot = height * 0.925
    top_margin = height * 0.07
    x0, x1 = width * 0.04, width * 0.96
    regions: list[list[dict]] = []
    for i, h in enumerate(heads):
        nxt = heads[i + 1] if i + 1 < len(heads) else None
        regs = []
        if nxt and nxt.page == h.page:
            regs.append((h.page, h.y - 6, nxt.y - 8))
        else:
            regs.append((h.page, h.y - 6, foot))
            if nxt:
                for p in range(h.page + 1, nxt.page + 1):
                    end = nxt.y - 8 if p == nxt.page else foot
                    body = [l for l in pages[p] if l.y0 < end and l.y1 < foot]
                    if body:  # 見出しより上に本文がある＝前の問の続き
                        regs.append((p, max(top_margin, min(l.y0 for l in body) - 6), end))
        regions.append([{"page": p, "rect": [round(x0, 1), round(y0, 1), round(x1, 1), round(y1, 1)]}
                        for p, y0, y1 in regs if y1 - y0 > 12])
    return regions


def region_text(pages: list[list[Line]], regs: list[dict]) -> str:
    out = []
    for r in regs:
        _, y0, _, y1 = r["rect"]
        out += [l.text for l in pages[r["page"]] if l.y0 >= y0 - 2 and l.y1 <= y1 + 2]
    return "\n".join(out)


def ingest(exam: str, part: str) -> dict:
    pool, expected, part_label, exam_name = PARTS[part]
    qs_id, ans_id = f"{exam}_{part}_qs", f"{exam}_{part}_ans"
    docs = manifest()
    doc = open_doc(qs_id)
    width, height = doc[0].rect.width, doc[0].rect.height
    pages = [ocr_page(p) for p in doc]
    heads, issues = find_heads(collect_candidates(pages, width), expected)
    if len(heads) < expected:
        # 取りこぼしがあれば高解像度（300・400dpi）で読み直し、候補を合わせて再判定する。
        # それでも読めない見出しは、原本を目視して記録した位置（overrides/mcq_heads.yaml）を候補に足す
        merged = collect_candidates(pages, width)
        extra = [collect_candidates([ocr_page(p, dpi=dpi) for p in doc], width) for dpi in (300, 400)]
        extra.append(manual_heads(exam, part))
        for c in (c for cands in extra for c in cands):
            if not any(m[0] == c[0] and abs(m[1] - c[1]) < 6 for m in merged):
                merged.append(c)
            else:  # 同じ行なら番号候補を合わせる
                merged = [(m[0], m[1], m[2] | c[2], m[3]) if m[0] == c[0] and abs(m[1] - c[1]) < 6 else m
                          for m in merged]
        merged.sort(key=lambda c: (c[0], c[1]))
        heads, issues = find_heads(merged, expected)
        issues += [f"問{n}: 見出しをOCRが読めないため、原本を目視して記録した位置を使用" for n in manual_heads_nos(exam, part)
                   if any(h.no == n for h in heads)]
    if heads and heads[0].no == 2:
        # 先頭ページの「問1」だけをOCRが落とす場合がある。問2より上に本文があれば、それが問1
        h2 = heads[0]
        above = [l for l in pages[h2.page] if height * 0.07 < l.y0 < h2.y - 10]
        if above:
            heads.insert(0, Head(1, h2.page, min(l.y0 for l in above), True))
            issues.append("問1: 見出しをOCRが読めないため、問2より上の本文を問1として補完")
    answers, answer_method = parse_answers(ans_id, expected)
    regions = build_regions(heads, pages, height, width)
    label = exam_label(exam)
    items = []
    for h, regs in zip(heads, regions):
        item_issues = [s for s in issues if s.startswith(f"問{h.no}:")]
        if not regs:
            item_issues.append("切り抜き範囲が空")
        if answers[h.no - 1] is None:
            item_issues.append(f"IPAの注記: {answer_note(ans_id)}（正解なし）。出題しない")
        items.append({
            "id": f"ipa:{exam}:{part.replace('_', ':')}:q{h.no:02d}",
            "no": h.no,
            "answer": answers[h.no - 1],
            "regions": regs,
            "ocr_text": region_text(pages, regs),
            "verified": not item_issues,
            "issues": item_issues,
        })
    pool_issues = []
    if len(heads) != expected:
        pool_issues.append(f"見出しを {len(heads)}/{expected} 問しか検出できない")
    data = {
        "pool": pool,
        "exam": exam,
        "exam_label": label,
        "exam_name": citation_name(part, exam) or exam_name,
        **({"citation_exam_name": citation_name(part, exam)} if citation_name(part, exam) else {}),
        "part": part,
        "part_label": part_label,
        "format": "mcq4",
        "choices": list(CHOICES),
        "question_doc": {"id": qs_id, "sha256": docs[qs_id]["sha256"]},
        "answer_doc": {"id": ans_id, "sha256": docs[ans_id]["sha256"], "method": answer_method},
        "page_size": [round(width, 2), round(height, 2)],
        "verified": not pool_issues,
        "issues": pool_issues,
        "segmentation_review": None,
        "items": items,
    }
    apply_review(data, expected)
    write_json(POOLS / pool / f"{exam}.json", data)
    return data


def apply_review(data: dict, expected: int) -> None:
    """目視確認の記録（範囲ハッシュ）と一致する回は、補完した見出しの問も verified にする（issuesは記録として残す）。"""
    items = data["items"]
    if len(items) != expected:
        return
    h = regions_hash(items)
    if reviewed_hash(data["exam"], data["part"]) == h:
        data["segmentation_review"] = {"method": "visual-contact-sheet", "regions_sha256": h}
        for it in items:
            it["verified"] = it["answer"] is not None  # IPAが正解なしとした問は出題しない


def record_review(exams_: list[str], only: set[str] | None = None) -> None:
    """目視確認した試験の切り抜き範囲ハッシュを記録する（tools.ingest.sheet で確認した後に実行）。"""
    data = yaml.safe_load(REVIEW.read_text("utf-8"))
    hashes = data.get("regions_sha256") or {}
    for exam in exams_:
        for part in mcq_parts(exam, only):
            pool = PARTS[part][0]
            d = json.loads((POOLS / pool / f"{exam}.json").read_text("utf-8"))
            hashes[f"{exam}_{part}"] = regions_hash(d["items"])
    data["regions_sha256"] = dict(sorted(hashes.items()))
    head = REVIEW.read_text("utf-8").split("regions_sha256:")[0].rstrip()
    REVIEW.write_text(head + "\n" + yaml.safe_dump({"regions_sha256": data["regions_sha256"]}, allow_unicode=True), "utf-8")
    # 記録した範囲をプールへ反映する（OCRをやり直さない）
    for exam in exams_:
        for part in mcq_parts(exam, only):
            path = POOLS / PARTS[part][0] / f"{exam}.json"
            d = json.loads(path.read_text("utf-8"))
            apply_review(d, PARTS[part][1])
            write_json(path, d)


def main(argv: list[str]) -> int:
    if argv[:1] == ["--record-review"]:
        record_review(*targets(argv[1:], PARTS))
        return 0
    bad = 0
    exams_, only = targets(argv, PARTS)
    for exam in exams_:
        for part in mcq_parts(exam, only):
            try:
                d = ingest(exam, part)
            except (ValueError, FileNotFoundError) as e:  # 1つの回の失敗で残りを止めない
                bad += 1
                print(f"ERROR {exam} {part:9} {e}")
                continue
            nv = sum(1 for i in d["items"] if not i["verified"])
            status = "OK" if d["verified"] and not nv else "CHECK"
            bad += status != "OK"
            print(f"{status:5} {exam} {part:9} items={len(d['items'])} unverified={nv} {d['issues']}")
            for i in d["items"]:
                if i["issues"]:
                    print("      ", i["id"], i["issues"])
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
