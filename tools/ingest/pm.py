"""午後（記述・論述）の取込み。ST: 午後Ⅰ（記述, B-1）・午後Ⅱ（論述, B-2）。SC: 午後Ⅰ・午後Ⅱ・午後（すべて記述, B）。

問題冊子は画像のみ: OCRで「問N」見出しのあるページを求め、問ごとのページ範囲（原本ページ画像で表示）を決める。
解答例・出題趣旨・採点講評はテキスト層から逐語で取り込む（PDF組版の改行を除く以外は変更しない）。
B-1の設問構造（設問N(k)）は公式解答例の並びから作る。字数制限は問題冊子のOCRからの読取りで、
「原本で確認」の目安として扱う（公式の値として断定しない）。
"""
from __future__ import annotations

import hashlib
import json
import re
import sys

import yaml

from .common import (OVERRIDES, PM_PARTS, POOLS, pm_spec, citation_name, doc_text_lines, exam_label, exam_name, join_paragraph,
                     manifest, max_question, open_doc, parts, targets, write_json)
from .mcq import REVIEW
from .ocr import ocr_page

ZEN = str.maketrans("１２３４５６７８９０", "1234567890")


def qnum(qmax: int = 4) -> str:
    """問番号の正規表現（グループ1つ）。高度試験・支援士は問1〜4、応用情報の午後は問1〜11（全角数字も受ける）。"""
    return "([1-4１-４])" if qmax == 4 else "(1[01]|１[０１]|[1-9１-９])"


def split_by_question(lines: list[str], qmax: int = 4) -> dict[str, list[str]]:
    """「問N」単独行で区切る。'全問共通' は common に入れる。"""
    head = re.compile(rf"^問\s*{qnum(qmax)}\s*$")
    out: dict[str, list[str]] = {}
    cur = "preamble"
    for s in lines:
        m = head.match(s)
        if m:
            cur = m[1].translate(ZEN)
            out[cur] = []
            continue
        if s == "全問共通":
            cur = "common"
            out[cur] = []
            continue
        out.setdefault(cur, []).append(s)
    return out


def parse_pm1_answers(lines: list[str], qmax: int = 4) -> dict:
    """問ごとに 出題趣旨 と 設問ごとの解答例 を取り出す。"""
    result = {}
    for q, body in split_by_question(lines, qmax).items():
        if not q.isdigit():
            continue
        try:
            i_intent = body.index("出題趣旨")
        except ValueError:
            continue
        # 表の見出し行（設問 / 解答例・解答の要点 / 備考）の位置
        i_table = next((i for i, s in enumerate(body) if s.startswith("解答例")), None)
        intent_end = i_table - 1 if i_table and body[i_table - 1] == "設問" else i_table
        intent = join_paragraph(body[i_intent + 1:intent_end])
        rows = body[i_table + 1:] if i_table is not None else []
        if rows and rows[0] == "備考":
            rows = rows[1:]
        answers: list[dict] = []
        cur_set = None
        if rows and not any(re.match(r"^設問\s*[0-9０-９]", s) for s in rows) and rows[0].startswith("(1)"):
            # 設問が1つだけの問（DB 午後Ⅱ 問2 など）は、表が「設問1」を書かずに「(1)」から始まる
            cur_set = "1"
        for s in rows:
            m = re.match(r"^設問\s*([0-9０-９]+)\s*(.*)$", s)
            if m:
                cur_set = m[1].translate(ZEN)
                rest = m[2].strip()
                if rest:
                    answers.append(_answer_entry(cur_set, rest))
                continue
            if cur_set is None:
                continue
            m = re.match(r"^(\([0-9a-z]+\)|（[0-9０-９a-z]+）)\s*(.*)$", s)
            if m:
                answers.append({"setsumon": cur_set, "sub": m[1].translate(ZEN).replace("（", "(").replace("）", ")"),
                                "answer": m[2].strip()})
            elif answers and answers[-1]["setsumon"] == cur_set:
                answers[-1]["answer"] = (answers[-1]["answer"] + ("\n" if re.match(r"^[②-⑨・]", s) else "") + s).strip()
            else:
                answers.append({"setsumon": cur_set, "sub": "", "answer": s})
        result[q] = {"intent": intent, "answers": _merge_alternatives(answers)}
    return result


def _merge_alternatives(answers: list[dict]) -> list[dict]:
    """同じ設問・小問の解答例が複数行ある（①〜③の別解を並べた表など）ときは1つの解答欄にまとめる。
    解答欄のキーは 設問+小問 なので、分けたままだと同じキーの欄が並んで入力が上書きされる。"""
    merged: list[dict] = []
    index: dict[tuple, int] = {}
    for a in answers:
        k = (a["setsumon"], a["sub"])
        if k in index:
            merged[index[k]]["answer"] += "\n" + a["answer"]
        else:
            index[k] = len(merged)
            merged.append(dict(a))
    return merged


def _answer_entry(setsumon: str, rest: str) -> dict:
    m = re.match(r"^(\([0-9a-z]+\))\s*(.*)$", rest)
    if m:
        return {"setsumon": setsumon, "sub": m[1], "answer": m[2].strip()}
    return {"setsumon": setsumon, "sub": "", "answer": rest}


_PART_HEAD = re.compile(r"^午後\s*[ⅠⅡ]\s*試験$")


def split_inline(lines: list[str], qmax: int = 4) -> dict[str, list[str]]:
    """見出し行の無い採点講評（R1以前）: 「問N（題名）では，…」で始まる段落ごとに区切る。

    題名を含む段落の行はそのまま本文に残す。表題と「午後Ⅱ試験」の後、最初の問までを全問共通とする。"""
    inline = re.compile(rf"^問\s*{qnum(qmax)}\s*[（(]")
    out: dict[str, list[str]] = {}
    cur = "preamble"
    for s in lines:
        m = inline.match(s)
        if m and m[1].translate(ZEN) not in out:
            cur = m[1].translate(ZEN)
            out[cur] = [s]
            continue
        if cur == "preamble" and _PART_HEAD.match(s):
            cur = "common"
            out[cur] = []
            continue
        out.setdefault(cur, []).append(s)
    return out


def parse_paragraphs(lines: list[str], qmax: int = 4) -> dict[str, str]:
    """採点講評・午後Ⅱ出題趣旨: 問ごと（と全問共通）の本文。"""
    out = {}
    parts = split_by_question(lines, qmax)
    if set(parts) == {"preamble"}:
        parts = split_inline(lines, qmax)
    for q, body in parts.items():
        if q == "preamble":
            continue
        if body and body[0] == "出題趣旨":
            body = body[1:]
        out[q] = join_paragraph(body)
    return out


_INSTRUCTION = ("注意事項", "答案用紙", "受験番号", "選択した場合に記入", "論述の対象とする", "問題番号",
                "記入方法", "己入方法")  # AU 午後Ⅱ「“あなたが携わったシステム監査…の概要”の記入方法」のページ。OCRは「記」を落とすことがある
_NON_CONTENT = ("メモ用紙", "白紙")
# 見出しも「次の記述を読んで」もOCRで拾えない問の開始ページ（原本を目視して記録。0始まりのページ番号）
STARTS = OVERRIDES / "pm_starts.yaml"


def manual_starts(doc_id: str) -> dict[int, str]:
    data = yaml.safe_load(STARTS.read_text("utf-8")) if STARTS.exists() else {}
    return {int(pg): str(q) for q, pg in ((data or {}).get(doc_id) or {}).items()}


def question_pages(doc_id: str, expected: list[str], qmax: int = 4) -> tuple[dict[str, list[int]], dict[str, str], list[str]]:
    """OCRで各問の開始ページを求め、問ごとのページ番号列・OCRテキスト・補完の記録を返す。

    expected は公式解答例（出題趣旨）にある問番号。見出しは 問1 から順にしか受け付けない。
    「問2を選択した場合に記入」のような指示文は、問番号の直後が助詞なので見出しとみなさない。
    """
    doc = open_doc(doc_id)
    width = doc[0].rect.width
    head = re.compile(rf"^問\s*{qnum(qmax)}(?![0-9])(.?)")
    starts: dict[str, int] = {}
    texts: list[str] = []
    tops: list[str] = []  # 各ページ先頭3行（見出しを落としたときの補完に使う）
    instruction_pages: list[int] = [0]
    notes: list[str] = []
    end = doc.page_count
    manual = manual_starts(doc_id)

    def fill_by_title(missing: list[str], prev: int, stop: int) -> bool:
        """白紙で区切られない回（応用情報の午後: 問の直後に次の問が続く）向け。問の1ページ目は見出しの次が
        「〜に関する次の記述を読んで，設問に答えよ。」なので、先頭3行にそれがあるページを落とした問の開始とみなす。
        数が落とした問の数と一致するときだけ使う。"""
        cands = [p for p in range(prev + 1, stop) if "次の記述を" in tops[p]]
        if len(cands) != len(missing):
            return False
        for miss, b in zip(missing, cands):
            starts[miss] = b
            notes.append(f"問{miss}: 見出しをOCRが読めないため、先頭に「次の記述を読んで」があるページ（p{b}）から問{miss}とした")
        return True

    for pi in range(doc.page_count):
        lines = ocr_page(doc[pi])
        texts.append("\n".join(l.text for l in lines))
        tops.append("".join(l.text for l in lines[:3]))
        if pi == 0:
            continue
        joined = texts[-1]
        # 裏表紙（注意事項の続き）から後は問題ではない。OCRは「問題」を「同題」と読むことがある（SC 平成28年度秋期 午後Ⅱ）
        if "質問にはお答えできません" in joined or "注意事項は問題冊子の表紙" in joined:
            end = min(end, pi)
        if not starts and any(k in joined for k in _INSTRUCTION):
            instruction_pages.append(pi)
        if qmax > 4 and "問題一覧" in joined:
            # 応用情報の午後: 表紙の次の〔問題一覧〕（問番号・分野・必須/選択の表）の「問1」を見出しと取り違えない
            instruction_pages.append(pi)
            continue
        if manual.get(pi) == str(len(starts) + 1):
            starts[manual[pi]] = pi
            notes.append(f"問{manual[pi]}: 見出しをOCRが読めないため、原本を目視して記録した開始ページ（p{pi}）を使用")
            continue
        top = lines[:6]  # 問は新しいページの先頭から始まる
        if qmax > 4 and any(l.text.startswith("問") and l.x0 <= width * 0.3 and not head.match(l.text) for l in top):
            # 応用情報の午後: 「問10」を「問純」「問囲」と読む（200dpi）。問で始まるのに番号が読めない
            # ページだけ高解像度で読み直す（高度試験・支援士の問1〜4では起きないので対象外）
            for dpi in (300, 400):
                hi = ocr_page(doc[pi], dpi=dpi)[:6]
                if any(head.match(l.text) for l in hi if l.text.startswith("問")):
                    top = hi
                    break
        for ln in top:
            # 応用情報の午後: OCRは「問11」を「問1 1」と2桁の間に空白を入れて読む
            text = re.sub(r"^問\s*(\d)\s+(\d)", r"問\1\2", ln.text) if qmax > 4 else ln.text
            m = head.match(text)
            if not m or ln.x0 > width * 0.3 or (m[2] and m[2] in "をはがのにでとも,，、)）"):
                continue
            q = m[1].translate(ZEN)
            want = str(len(starts) + 1) if len(starts) + 1 <= len(expected) else None
            if q == want and q not in starts:
                starts[q] = pi
            elif q == str(len(starts) + 2) and "1" not in starts and not starts:
                # 問1の見出しだけOCRが落とした: 指示ページの次から問1とする
                first = max(instruction_pages) + 1
                if first < pi:
                    starts["1"] = first
                    starts[q] = pi
                    notes.append(f"問1: 見出しをOCRが読めないため、指示ページ（p{first - 1}）の次ページから問1とした")
            elif starts and q.isdigit() and int(q) > len(starts) + 1 and q in expected:
                # 問1以外の見出しをOCRが落とした（SA 令和4年度春期 午後Ⅰ 問2、応用情報の問8〜11 など）: 問は白紙・
                # メモ用紙のページで区切られる。前の問からこの問までの間で「白紙の次に本文が来る」境目が、落とした
                # 問の数と同じだけあるときだけ、その境目から順に落とした問が始まるとみなす
                prev = starts[str(len(starts))]
                missing = [str(n) for n in range(len(starts) + 1, int(q))]
                blank = [p for p in range(prev + 1, pi) if len(texts[p].strip()) <= 20
                         or any(k in texts[p] for k in _NON_CONTENT)]
                bounds = [b + 1 for b in blank if b + 1 < pi and b + 1 not in blank]
                if len(bounds) == len(missing):
                    for miss, b in zip(missing, bounds):
                        starts[miss] = b
                        notes.append(f"問{miss}: 見出しをOCRが読めないため、前の問の後の白紙ページ（p{b - 1}）の次ページから問{miss}とした")
                    starts[q] = pi
                elif fill_by_title(missing, prev, pi):
                    starts[q] = pi
    rest = [q for q in expected if q not in starts]
    if starts and rest and len(starts) + len(rest) == len(expected) and min(map(int, rest)) == len(starts) + 1:
        # 末尾の問の見出しを落とした（後ろに見出しが無いので上の補完が効かない）: 同じ規則で冊子の終わりまでを見る
        prev = starts[str(len(starts))]
        blank = [p for p in range(prev + 1, end) if len(texts[p].strip()) <= 20
                 or any(k in texts[p] for k in _NON_CONTENT)]
        bounds = [b + 1 for b in blank if b + 1 < end and b + 1 not in blank]
        if len(bounds) == len(rest):
            for miss, b in zip(rest, bounds):
                starts[miss] = b
                notes.append(f"問{miss}: 見出しをOCRが読めないため、前の問の後の白紙ページ（p{b - 1}）の次ページから問{miss}とした")
        else:
            fill_by_title(rest, prev, end)
    order = sorted(starts, key=int)
    pages: dict[str, list[int]] = {}
    for k, q in enumerate(order):
        stop = starts[order[k + 1]] if k + 1 < len(order) else end
        # 白紙・ページ番号だけのページは除く。ただし設問の最後の1行だけが次ページに送られたページ
        # （SM 令和元年度秋期 午後Ⅰ 問1 の「か。40字以内で答えよ。」）は問のページに含める
        keep = [p for p in range(starts[q], stop) if len(texts[p].strip()) > 20
                or re.search(r"(答え|述べ)よ", texts[p])]
        # メモ用紙・白紙のページは問の後ろ（冊子の末尾）にだけ来る。本文に「メモ用紙」が出る問（SC 令和5年度秋期
        # 午後 問4 の表4「IDとPWをメモ用紙などに書き写して」）があるため、末尾に続くページだけを除く
        while keep and any(k in texts[keep[-1]] for k in _NON_CONTENT):
            keep.pop()
        pages[q] = keep
    q_text = {q: "\n".join(texts[p] for p in ps) for q, ps in pages.items()}
    return pages, q_text, notes


_LIMIT = re.compile(r"([0-9]{2,3})字以内")


def answer_regions(doc_id: str, qmax: int = 4) -> dict[str, list[dict]]:
    """テキスト層のある解答例PDFで、各問のブロック（「問N」見出し～次の見出し）の切り抜き範囲を返す。

    古い年度の解答例は表組みで、テキスト抽出ではセルの順序が崩れる。公式解答例の表示は
    この範囲を原本から描画して行い、抽出テキストは補助（AIの文脈・入力欄の構成）にだけ使う。
    """
    doc = open_doc(doc_id)
    heads: list[tuple[str, int, float]] = []
    content: dict[int, tuple[float, float]] = {}
    for pi, page in enumerate(doc):
        ys = []
        for b in page.get_text("dict")["blocks"]:
            for ln in b.get("lines", []):
                t = "".join(s["text"] for s in ln["spans"]).strip()
                if not t or "©" in t or re.fullmatch(r"\d+/\d+", t):
                    continue
                ys.append((ln["bbox"][1], ln["bbox"][3]))
                m = re.fullmatch(rf"問\s*{qnum(qmax)}", t)
                if m:
                    heads.append((m[1].translate(ZEN), pi, ln["bbox"][1]))
        if ys:
            content[pi] = (min(y0 for y0, _ in ys), max(y1 for _, y1 in ys))
    width = doc[0].rect.width
    x0, x1 = 30.0, width - 30.0
    out: dict[str, list[dict]] = {}
    for k, (q, pi, y) in enumerate(heads):
        nxt = heads[k + 1] if k + 1 < len(heads) else None
        regs = []
        if nxt and nxt[1] == pi:
            regs.append((pi, y - 4, nxt[2] - 4))
        else:
            regs.append((pi, y - 4, content[pi][1] + 4))
            last = nxt[1] if nxt else max(content)
            for p in range(pi + 1, last + 1):
                if p not in content:
                    continue
                top = content[p][0] - 4
                bottom = nxt[2] - 4 if (nxt and p == nxt[1]) else content[p][1] + 4
                if bottom - top > 12:
                    regs.append((p, top, bottom))
        out[q] = [{"page": p, "rect": [x0, round(a, 1), x1, round(b, 1)]} for p, a, b in regs]
    return out


def pages_hash(items: list[dict]) -> str:
    payload = json.dumps([[i["no"], i["pages"]] for i in items], sort_keys=True)
    return hashlib.sha256(payload.encode()).hexdigest()[:16]


def apply_review(data: dict) -> None:
    """tools.ingest.pm_sheet で目視確認したページ割当て（ハッシュ一致）なら、補完した問も verified にする。"""
    key = f"{data['exam']}_{data['part']}"
    review = yaml.safe_load(REVIEW.read_text("utf-8")).get("regions_sha256", {}) if REVIEW.exists() else {}
    h = pages_hash(data["items"])
    data["segmentation_review"] = None
    if review.get(key) == h and not data["issues"]:
        data["segmentation_review"] = {"method": "visual-contact-sheet", "regions_sha256": h}
        for it in data["items"]:
            # ページ割当て由来の issue だけを解消扱いにする（解答例が取れない等は残す）
            if all(s.startswith("問") and "見出し" in s for s in it["issues"]):
                it["verified"] = True


def pm_parts(exam: str, only: set[str] | None = None) -> list[str]:
    """その回で台帳にある午後の区分（PM_PARTS の順）。only を渡すとその区分だけ。"""
    have = set(parts(exam))
    return [p for p in PM_PARTS if p in have and (not only or p in only)]


def record_review(exams_: list[str], only: set[str] | None = None) -> None:
    data = yaml.safe_load(REVIEW.read_text("utf-8"))
    hashes = data.get("regions_sha256") or {}
    for exam in exams_:
        for part in pm_parts(exam, only):
            pool = pm_spec(part, exam)[0]
            d = json.loads((POOLS / pool / f"{exam}.json").read_text("utf-8"))
            hashes[f"{exam}_{part}"] = pages_hash(d["items"])
    head = REVIEW.read_text("utf-8").split("regions_sha256:")[0].rstrip()
    REVIEW.write_text(head + "\n" + yaml.safe_dump({"regions_sha256": dict(sorted(hashes.items()))},
                                                   allow_unicode=True), "utf-8")
    # 記録したページ割当てをプールへ反映する（OCRをやり直さないので、設問の切り抜き範囲も残る）
    for exam in exams_:
        for part in pm_parts(exam, only):
            path = POOLS / pm_spec(part, exam)[0] / f"{exam}.json"
            d = json.loads(path.read_text("utf-8"))
            apply_review(d)
            write_json(path, d)


def b1_limits(ocr_text: str) -> list[int]:
    return [int(n) for n in _LIMIT.findall(ocr_text) if 5 <= int(n) <= 150]


def _names(part: str, exam: str) -> dict:
    """プールに書く試験名。出典表記がコースの試験名と異なる回（SCの平成28年度）だけ citation_exam_name を持つ。"""
    cite = citation_name(part, exam)
    return {"exam_name": exam_name(part, exam), **({"citation_exam_name": cite} if cite else {})}


def ingest_written(exam: str, part: str) -> dict:
    pool, part_label, _fmt = pm_spec(part, exam)
    docs = manifest()
    qmax = max_question(part)
    qs, ans, cmnt = (f"{exam}_{part}_{k}" for k in ("qs", "ans", "cmnt"))
    answers = parse_pm1_answers(doc_text_lines(ans), qmax)
    ans_regions = answer_regions(ans, qmax)
    pages, q_text, notes = question_pages(qs, sorted(answers, key=int), qmax)
    comments = parse_paragraphs(doc_text_lines(cmnt), qmax)
    items = []
    for q, ps in pages.items():
        a = answers.get(q, {"intent": "", "answers": []})
        limits = b1_limits(q_text[q])
        fields = a["answers"]
        issues = []
        if not ps:
            issues.append("問題ページを特定できない")
        if not a["intent"]:
            issues.append("出題趣旨を解答例PDFから取り出せない")
        if not fields:
            issues.append("設問別の解答例を取り出せない")
        if not ans_regions.get(q):
            issues.append("解答例PDFで問の範囲を特定できない")
        issues += [n for n in notes if n.startswith(f"問{q}:")]
        mapped = len(limits) == len(fields) and bool(fields)
        items.append({
            "id": f"ipa:{exam}:{part.replace('_', ':')}:q{int(q)}",
            "no": int(q),
            "pages": ps,
            "intent": a["intent"],
            "fields": [dict(f, limit=(limits[i] if mapped else None)) for i, f in enumerate(fields)],
            "fields_note": "解答例の文字列は公式PDFからの抽出（表組みの年度はセル順が崩れる場合がある）。表示は answer_regions の原本を正とする",
            "answer_regions": ans_regions.get(q, []),
            "limits_note": "機械読取（原本の設問で確認）" if mapped else "原本の設問を参照",
            "comment": comments.get(q, ""),
            "ocr_text": q_text[q],
            "verified": not issues,
            "issues": issues,
        })
    missing = sorted(set(answers) - set(pages), key=int)
    data = {
        "issues": [f"問{m}: 問題ページを特定できない" for m in missing],
        "pool": pool, "exam": exam, "exam_label": exam_label(exam), **_names(part, exam),
        "part": part, "part_label": part_label, "format": "written",
        "question_doc": {"id": qs, "sha256": docs[qs]["sha256"]},
        "answer_doc": {"id": ans, "sha256": docs[ans]["sha256"]},
        "comment_doc": {"id": cmnt, "sha256": docs[cmnt]["sha256"]},
        "comment_common": comments.get("common", ""),
        "items": items,
    }
    apply_review(data)
    write_json(POOLS / pool / f"{exam}.json", data)
    return data


def ingest_essay(exam: str, part: str, limits: dict[str, dict]) -> dict:
    pool, part_label, _fmt = pm_spec(part, exam)
    docs = manifest()
    qs, ans, cmnt = (f"{exam}_{part}_{k}" for k in ("qs", "ans", "cmnt"))
    intents = parse_paragraphs(doc_text_lines(ans))
    pages, q_text, notes = question_pages(qs, sorted((k for k in intents if k.isdigit()), key=int))
    comments = parse_paragraphs(doc_text_lines(cmnt))
    items = []
    for q, ps in pages.items():
        issues = []
        if not ps:
            issues.append("問題ページを特定できない")
        if not intents.get(q):
            issues.append("出題趣旨を取り出せない")
        issues += [n for n in notes if n.startswith(f"問{q}:")]
        items.append({
            "id": f"ipa:{exam}:{part.replace('_', ':')}:q{int(q)}",
            "no": int(q),
            "pages": ps,
            "intent": intents.get(q, ""),
            "comment": comments.get(q, ""),
            "ocr_text": q_text[q],
            "verified": not issues,
            "issues": issues,
        })
    missing = sorted({k for k in intents if k.isdigit()} - set(pages), key=int)
    data = {
        "issues": [f"問{m}: 問題ページを特定できない" for m in missing],
        "pool": pool, "exam": exam, "exam_label": exam_label(exam), **_names(part, exam),
        "part": part, "part_label": part_label, "format": "essay",
        "question_doc": {"id": qs, "sha256": docs[qs]["sha256"]},
        "answer_doc": {"id": ans, "sha256": docs[ans]["sha256"]},
        "comment_doc": {"id": cmnt, "sha256": docs[cmnt]["sha256"]},
        "comment_common": comments.get("common", ""),
        "limits": limits,
        "items": items,
    }
    apply_review(data)
    write_json(POOLS / pool / f"{exam}.json", data)
    return data


def refresh_comments(exams_: list[str], only: set[str] | None = None) -> int:
    """採点講評だけを原本のテキスト層から取り直す。OCR・ページ範囲・切り抜きは触らない。"""
    changed = 0
    for exam in exams_:
        for part in pm_parts(exam, only):
            path = POOLS / pm_spec(part, exam)[0] / f"{exam}.json"
            data = json.loads(path.read_text("utf-8"))
            if data["comment_doc"]["sha256"] != manifest()[f"{exam}_{part}_cmnt"]["sha256"]:
                raise ValueError(f"{exam} {part}: 採点講評の原本が台帳と一致しません")
            comments = parse_paragraphs(doc_text_lines(f"{exam}_{part}_cmnt"), max_question(part))
            before = json.dumps(data, ensure_ascii=False, sort_keys=True)
            data["comment_common"] = comments.get("common", "")
            for it in data["items"]:
                it["comment"] = comments.get(str(it["no"]), "")
            if json.dumps(data, ensure_ascii=False, sort_keys=True) != before:
                write_json(path, data)
                changed += 1
                print(f"{exam} {part}: 採点講評を更新")
    return changed


def refresh_limits() -> None:
    """論述プールの設問別字数だけを pm2_limits.yaml から入れ直す（OCRも設問の切り抜きもやり直さない）。"""
    from .common import OVERRIDES
    limits_all = yaml.safe_load((OVERRIDES / "pm2_limits.yaml").read_text("utf-8"))
    for f in sorted(POOLS.glob("*/*.json")):
        if f.name == "fields.json":
            continue
        d = json.loads(f.read_text("utf-8"))
        if d.get("format") != "essay":
            continue
        limits = essay_limits(limits_all, d["exam"], d["part"])
        if d.get("limits") != limits:
            d["limits"] = limits
            write_json(f, d)
        print(f"{'OK' if limits else 'MISSING':7} {f.parent.name} {d['exam']}")


def essay_limits(limits_all: dict, exam: str, part: str) -> dict:
    """論述の設問別字数。STは exams（回ごと）、ほかの区分は parts.<区分>.<回> に置く。"""
    if part == "st_pm2":
        return limits_all["exams"].get(exam) or {}
    return ((limits_all.get("parts") or {}).get(part) or {}).get(exam) or {}


def main(argv: list[str]) -> int:
    if argv[:1] == ["--record-review"]:
        record_review(*targets(argv[1:], PM_PARTS))
        return 0
    if argv[:1] == ["--comments"]:
        refresh_comments(*targets(argv[1:], PM_PARTS))
        return 0
    if argv[:1] == ["--limits"]:
        refresh_limits()
        return 0

    from .common import OVERRIDES
    limits_all = yaml.safe_load((OVERRIDES / "pm2_limits.yaml").read_text("utf-8"))
    bad = 0
    exams_, only = targets(argv, PM_PARTS)
    for exam in exams_:
        done = []
        for part in pm_parts(exam, only):
            if pm_spec(part, exam)[2] == "essay":
                done.append(ingest_essay(exam, part, essay_limits(limits_all, exam, part)))
            else:
                done.append(ingest_written(exam, part))
        for d in done:
            nv = [i for i in d["items"] if not i["verified"]]
            bad += bool(nv) or bool(d["issues"])
            pages = {i["no"]: i["pages"] for i in d["items"]}
            extra = ""
            if d["format"] == "written":
                extra = " fields=" + ",".join(f"{len(i['fields'])}{'L' if i['fields'] and i['fields'][0]['limit'] else ''}" for i in d["items"])
            print(f"{'OK' if not nv else 'CHECK':5} {exam} {d['part']} q={len(d['items'])} pages={pages}{extra}"
                  f"{' limits=MISSING' if d['format'] == 'essay' and not d['limits'] else ''}")
            for i in nv:
                print("      ", i["id"], i["issues"])
            for m in d["issues"]:
                print("      ", m)
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
