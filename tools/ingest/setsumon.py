"""午後Ⅰ（B-1）・午後Ⅱ（B-2）の「設問」の切り抜き範囲。回答欄に原本の設問を並べるために使う。

  python -m tools.ingest.setsumon                    全年度の範囲を作り直す（tools.ingest.pm の後に実行）
  python -m tools.ingest.setsumon --sheet <outdir>   目視確認シート（切り抜きの実物を並べる）
  python -m tools.ingest.setsumon --record-review    目視確認後に範囲ハッシュを記録

問題冊子は画像のみなので、OCRは「設問N」見出しの位置を求めるためだけに使う（文字は表示に使わない）。
見出しの並びが公式解答例の設問の並び（B-1）／ア・イ・ウ（B-2）と一致した問だけ範囲を作る。
画面に出すのは、確認シートで目視し、ハッシュを overrides/setsumon_review.yaml に記録した範囲だけ。
tools.ingest.pm をやり直すと範囲は消えるので、その後にこのツールと目視確認をやり直す。
"""
from __future__ import annotations

import hashlib
import json
import re
import sys
from pathlib import Path

import numpy as np
import pymupdf
import yaml

from .common import OVERRIDES, PM_PARTS, POOLS, pm_spec, open_doc, parts, targets, write_json

REVIEW = OVERRIDES / "setsumon_review.yaml"


def pm_pools(exam: str, only: set[str] | None = None) -> list[tuple[str, str]]:
    """その回の午後の (プール, 区分)。only を渡すとその区分だけ。"""
    have = set(parts(exam))
    return [(pm_spec(part, exam)[0], part) for part in PM_PARTS if part in have and (not only or part in only)]
ZEN = str.maketrans("１２３４５６７８９", "123456789")
# OCRは「設」を「殳」「言殳」と読んだり落としたりする（実測）。小書きのァィゥは ア・イ・ウ の誤読として受ける。
# 「設」を落とした「問N」は問の見出し・冒頭の「設問1～3に答えよ」と紛れるので、先頭ページの上部では受けない
_HEAD = re.compile(r"^(設|股|殳|言殳)?[問間]\s*([1-9１-９アイウァィゥ])")
LEAD_ZONE = 150.0
_BRACKET_HEAD = re.compile(r"^〔[^〕]{1,40}〕について.*答")
# 設問が1つだけの問は番号の無い「設問 次の(1)～(3)に答えよ。」（DB 平成28年度春期 午後Ⅱ 問2）
_BARE_HEAD = re.compile(r"^(設|股|殳|言殳)[問間](?![0-9１-９アイウァィゥ]|\s*[でのはをにがと~～〜])")
_GARBLED = re.compile(r"[几殳又]|三ロ|=ロ")
OCR_DPIS = (200, 300, 400)
_KANA = {"ァ": "ア", "ィ": "イ", "ゥ": "ウ"}
PAD = 5.0      # 見出しの上に取る余白（pt）
MARGIN = 30.0  # 左右の余白（pt）。描画時にインクの無い部分は切り落とす


def expected_keys(item: dict, fmt: str) -> list[str]:
    if fmt == "essay":
        return ["ア", "イ", "ウ"]
    keys: list[str] = []
    for f in item["fields"]:
        if f["setsumon"] not in keys:
            keys.append(f["setsumon"])
    return keys


def ink_extent(page: pymupdf.Page) -> tuple[float, float] | None:
    """本文の上端と下端（表示座標, pt）。OCRは短い最終行（「えよ。」など）を落とすことがあるので、
    範囲の端はOCRの行ではなく画素から決める。下端のページ番号（本文から離れた低い1行）は本文に含めない。"""
    pix = page.get_pixmap(dpi=72, colorspace=pymupdf.csGRAY)
    a = np.frombuffer(pix.samples, dtype=np.uint8).reshape(pix.height, pix.width)
    m = int(MARGIN)
    rows = np.where((a[:, m:pix.width - m] < 160).sum(axis=1) >= 2)[0]
    if not len(rows):
        return None
    # インクのある行のかたまり（5px以内の切れ目はつなぐ。行間は10px以上ある）
    runs: list[list[int]] = [[int(rows[0]), int(rows[0])]]
    for y in rows[1:]:
        if y - runs[-1][1] <= 5:
            runs[-1][1] = int(y)
        else:
            runs.append([int(y), int(y)])
    last = runs[-1]
    if len(runs) > 1 and last[0] > pix.height * 0.88 and last[1] - last[0] < 16 and last[0] - runs[-2][1] > 12:
        runs.pop()
    return max(0.0, runs[0][0] - PAD), min(float(pix.height), runs[-1][1] + 1 + PAD)


def _is_footer(ln, height: float) -> bool:
    """ページ下端の「－10－」のようなページ番号。"""
    # 用紙の小さい回（AP 令和3年度秋期 午後）は最下行の「設問3」も下端の1割に入るので、見出しの形の行は除かない
    return ln.y0 > height * 0.9 and len(ln.text) <= 8 and not _HEAD.match(ln.text)


def _scan(doc: pymupdf.Document, pages: list[int], ocr, dpi: int):
    """番号の読めた見出し・見出しの断片かもしれない短い行・ページごとの本文の上下端。"""
    heads: list[tuple[str, int, float, float]] = []   # (設問, pages内の位置, 見出しの上端, 左端)
    shorts: list[tuple[int, float, float, str]] = []
    brackets: list[tuple[int, float]] = []   # 「設問N」が抜けて「〔…〕について，…に答えよ」だけ残った行
    extent: dict[int, tuple[float, float]] = {}
    for k, pno in enumerate(pages):
        page = doc[pno]
        lines = [ln for ln in ocr(page, dpi=dpi) if not _is_footer(ln, page.rect.height)]
        ink = ink_extent(page)
        if ink:
            extent[k] = ink
        for ln in lines:
            m = _HEAD.match(ln.text)
            # 「設問アで述べた…」のように直後が助詞の行は、前の設問を受けた本文で見出しではない（SA 令和3年度春期 午後Ⅱ 問3）
            # 「設問1～3に答えよ」（問の冒頭の指示。PM 令和2年度10月 午後Ⅰ 問3）も同じく見出しではない
            if m and ln.text[m.end():m.end() + 1] in tuple("でのはをにがと~～〜-－"):
                m = None
            if m and ln.x0 < page.rect.width * 0.3 and (m[1] or k > 0 or ln.y0 > LEAD_ZONE):
                key = m[2].translate(ZEN)
                heads.append((_KANA.get(key, key), k, ln.y0, ln.x0))
            elif _BARE_HEAD.match(ln.text) and ln.x0 < page.rect.width * 0.3:
                heads.append(("BARE", k, ln.y0, ln.x0))  # 設問が1つだけの問でだけ「設問1」とみなす（find_regions）
            elif len(ln.text) <= 4:
                shorts.append((k, ln.y0, ln.x0, ln.text))
            elif _BRACKET_HEAD.match(ln.text) and ln.x0 < page.rect.width * 0.4:
                brackets.append((k, ln.y0))
    return heads, shorts, extent, brackets


def _assign(keys: list[str], heads: list, frags: list, n_pages: int, loose: list | None = None):
    """設問は問の末尾に並ぶ。本文中の「設問1～3に答えよ」を拾わないよう、後ろから順に当てる。
    loose は最後の手段の候補（ページを限らない）。見出しにも同じページの断片にも当たらない設問だけに使う。"""
    chosen: list[tuple[str, int, float]] = []
    notes: list[str] = []
    limit = (n_pages, 0.0)
    for key in reversed(keys):
        cand = [(h[1], h[2]) for h in heads if h[0] == key and (h[1], h[2]) < limit]
        if not cand:
            # 断片は直後の見出しと同じページ（見出しがページ上部なら前ページも）のものだけを受ける
            cand = sorted((f[0], f[1]) for f in frags if (f[0], f[1] + 8) < limit
                          and (f[0] == limit[0] or (f[0] == limit[0] - 1 and limit[1] < LEAD_ZONE)))
            if not cand and loose:
                cand = sorted(c for c in loose if (c[0], c[1] + 8) < limit)
            if not cand:
                return None, [f"設問{key}の見出しをOCRで特定できない"]
            notes.append(f"設問{key}: 見出しをOCRが読めないため、見出し位置の断片行から補完した")
        chosen.insert(0, (key, *cand[-1]))
        limit = cand[-1]
    return chosen, notes[::-1]


def find_regions(doc: pymupdf.Document, pages: list[int], keys: list[str], ocr=None) -> tuple[dict, list[str], list[str]]:
    """keys の順に「設問N」見出しを探し、設問ごとの切り抜き範囲（表示座標）・問題点・補完の記録を返す。"""
    if ocr is None:
        from .ocr import ocr_page as ocr
    # 200dpi では見出しの行を落とすことがあり、解像度を上げると読める（実測）。番号の読めた見出しだけで
    # 全設問が埋まるまで解像度を上げて読み直す
    heads: list = []
    frags: list = []
    extent: dict[int, tuple[float, float]] = {}
    all_shorts: list = []
    all_brackets: list = []
    chosen = None
    for dpi in OCR_DPIS:
        found, shorts, ext, brs = _scan(doc, pages, ocr, dpi)
        found = [("1", *f[1:]) if f[0] == "BARE" else f for f in found if f[0] != "BARE" or keys == ["1"]]
        all_brackets += [b for b in brs if not any(o[0] == b[0] and abs(o[1] - b[1]) < 8 for o in all_brackets)]
        heads += [h for h in found if not any(o[0] == h[0] and o[1] == h[1] and abs(o[2] - h[2]) < 8 for o in heads)]
        extent = extent or ext
        all_shorts += shorts
        chosen, notes = _assign(keys, heads, [], len(pages))
        if chosen:
            break
    if not chosen:
        # それでも読めない見出しは「几又」「設」のような断片になっている（実測）。見出しと同じ左端にある短い行を
        # 断片の候補として当てる（補完として記録し、目視確認の対象にする）
        left = sorted(h[3] for h in heads)[len(heads) // 2] if heads else 0.0
        frags = [s for s in all_shorts if abs(s[2] - left) <= 6
                 and not any(h[1] == s[0] and abs(h[2] - s[1]) < 8 for h in heads)]
        chosen, notes = _assign(keys, heads, frags, len(pages))
    if not chosen:
        # 最後の手段（SC で実測）: 見出しの語が丸ごと抜けて「〔…〕について，…に答えよ。」だけが残った行と、
        # 「設」が崩れた形の断片（「几又」「ル又」「-三ロ」「ニ=ロ」）を、ページを限らずに当てる
        shaped = [(s[0], s[1]) for s in all_shorts if _GARBLED.search(s[3])
                  and (not heads or abs(s[2] - left) <= 6)]
        loose = sorted(set(shaped) | set(all_brackets))
        chosen, notes = _assign(keys, heads, frags, len(pages), loose)
        if not chosen:
            return {}, notes, []
    out: dict[str, list[dict]] = {}
    last = max(extent)
    for i, (key, k, y) in enumerate(chosen):
        nxt = chosen[i + 1] if i + 1 < len(chosen) else None
        end_k, end_y = (nxt[1], nxt[2] - PAD) if nxt else (last, extent[last][1])
        regs = []
        for p in range(k, end_k + 1):
            if p not in extent:
                continue
            top = y - PAD if p == k else extent[p][0]
            bottom = end_y if p == end_k else extent[p][1]
            if bottom - top > 12:
                width = doc[pages[p]].rect.width
                regs.append({"page": pages[p], "rect": [MARGIN, round(top, 1), round(width - MARGIN, 1), round(bottom, 1)]})
        if not regs:
            return {}, [f"設問{key}の範囲を作れない"], []
        out[key] = regs
    return out, [], notes


def regions_hash(items: list[dict]) -> str:
    payload = json.dumps([[i["no"], i.get("setsumon_regions") or {}] for i in items], sort_keys=True, ensure_ascii=True)
    return hashlib.sha256(payload.encode()).hexdigest()[:16]


def _reviewed() -> dict:
    return (yaml.safe_load(REVIEW.read_text("utf-8")).get("regions_sha256") or {}) if REVIEW.exists() else {}


def apply_review(data: dict) -> None:
    h = regions_hash(data["items"])
    ok = _reviewed().get(f"{data['exam']}_{data['part']}") == h
    data["setsumon_review"] = {"method": "visual-contact-sheet", "regions_sha256": h} if ok else None


def pool_file(pool: str, exam: str) -> Path:
    return POOLS / pool / f"{exam}.json"


def ingest(exam: str, pool: str) -> dict:
    path = pool_file(pool, exam)
    data = json.loads(path.read_text("utf-8"))
    doc = open_doc(data["question_doc"]["id"])
    for it in data["items"]:
        regions, issues, notes = find_regions(doc, it["pages"], expected_keys(it, data["format"]))
        it["setsumon_regions"] = regions
        it["setsumon_issues"] = issues
        it["setsumon_notes"] = notes
    apply_review(data)
    write_json(path, data)
    return data


def record_review(exams_: list[str], only: set[str] | None = None) -> None:
    hashes = _reviewed()
    for exam in exams_:
        for pool, part in pm_pools(exam, only):
            hashes[f"{exam}_{part}"] = regions_hash(json.loads(pool_file(pool, exam).read_text("utf-8"))["items"])
    head = REVIEW.read_text("utf-8").split("regions_sha256:")[0].rstrip() if REVIEW.exists() else ""
    REVIEW.write_text(head + "\n" + yaml.safe_dump({"regions_sha256": dict(sorted(hashes.items()))}, allow_unicode=True), "utf-8")
    for exam in exams_:
        for pool, _ in pm_pools(exam, only):
            data = json.loads(pool_file(pool, exam).read_text("utf-8"))
            apply_review(data)
            write_json(pool_file(pool, exam), data)


def make_sheets(out: Path, exams_: list[str], only: set[str] | None = None) -> list[Path]:
    """設問ごとの切り抜きの実物を、問・設問のラベルを付けて並べる。画面と同じ描画（render_png）を使う。"""
    from app.content.render import render_png
    out.mkdir(parents=True, exist_ok=True)
    made = []
    for exam in exams_:
        for pool, part in pm_pools(exam, only):
            data = json.loads(pool_file(pool, exam).read_text("utf-8"))
            doc = open_doc(data["question_doc"]["id"])
            cells = []
            for it in data["items"]:
                for key, regs in (it.get("setsumon_regions") or {}).items():
                    pix = pymupdf.Pixmap(render_png(doc, regs, dpi=100, trim=True))
                    cells.append((f"{exam} 問{it['no']} 設問{key}  p{','.join(str(r['page']) for r in regs)}", pix))
                for msg in it.get("setsumon_issues") or []:
                    cells.append((f"{exam} 問{it['no']} 範囲なし: {msg}", None))
            scale = 72 / 100
            width = max([p.width * scale for _, p in cells if p] + [400]) + 20
            height = sum(16 + (p.height * scale if p else 0) + 8 for _, p in cells) + 10
            sheet = pymupdf.open()
            sp = sheet.new_page(width=width, height=height)
            y = 5.0
            for label, pix in cells:
                sp.insert_text((8, y + 11), label, fontsize=9, fontname="japan", color=(0.8, 0, 0))
                y += 16
                if pix:
                    h = pix.height * scale
                    sp.insert_image(pymupdf.Rect(10, y, 10 + pix.width * scale, y + h), pixmap=pix)
                    sp.draw_rect(pymupdf.Rect(10, y, 10 + pix.width * scale, y + h), color=(0.2, 0.4, 0.9), width=0.6)
                    y += h
                y += 8
            path = out / f"setsumon_{exam}_{part}.png"
            sp.get_pixmap(dpi=100).save(path)
            made.append(path)
    return made


def main(argv: list[str]) -> int:
    if argv[:1] == ["--record-review"]:
        record_review(*targets(argv[1:], PM_PARTS))
        return 0
    if argv[:1] == ["--sheet"]:
        for p in make_sheets(Path(argv[1]), *targets(argv[2:], PM_PARTS)):
            print(p)
        return 0
    bad = 0
    exams_, only = targets(argv, PM_PARTS)
    for exam in exams_:
        for pool, part in pm_pools(exam, only):
            d = ingest(exam, pool)
            miss = [i for i in d["items"] if i["setsumon_issues"]]
            bad += bool(miss)
            print(f"{'OK' if not miss else 'CHECK':5} {exam} {part} "
                  + " ".join(f"問{i['no']}={len(i['setsumon_regions'])}" for i in d["items"])
                  + ("" if d["setsumon_review"] else "  （未確認）"))
            for i in d["items"]:
                if i["setsumon_issues"] or i["setsumon_notes"]:
                    print("      ", i["id"], i["setsumon_issues"] + i["setsumon_notes"])
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
