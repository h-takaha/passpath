"""問題文のOCRテキスト（ocr_text）を、ローカルの視覚言語モデル qwen3.5:9b で読み直す。

取込み（mcq / pm）は Windows OCR で行の位置を求め、問の境目・切り抜き範囲・見出しを決める。位置を返さない
LLM はこの役には使えないため、ここで置き換えるのは保存するテキストだけ（AIへの文脈・分野推定・画面のOCR表示に使う）。
2026-12-06 の比較では、文字誤り率が Windows OCR 0.8〜7.1% に対し qwen3.5:9b は 0%（CONTEXT.md）。

- 四択は問の切り抜き範囲、記述・論述は問のページ全体を 200dpi で画像にして書き起こさせる。
- LLM が本文を作り変えたり落としたりしていないかを、同じ範囲の Windows OCR と文字の出現数で照らす。
  数式・プログラム・図表では Windows OCR の行順が崩れるため、並び順（文字誤り率）では比べない。
  Qwen の文字のうち Windows にもある割合（適合率）< 0.75、または Windows の文字のうち Qwen にもある割合
  （再現率）< 0.85 の範囲は Windows OCR のまま残す。記号・句読点・空白は数えない。
- 結果は範囲の画像ごとに var/llm-ocr/ へキャッシュする。取込みをやり直すと ocr_text は Windows OCR に戻るので、
  その後にこのツールを再実行する（キャッシュがあれば LLM は呼ばない）。
- 各問に ocr_engine（"qwen3.5:9b" / "qwen3.5:9b+windows"（一部の範囲は Windows）/ "windows"）を残す。

  python -m tools.ingest.retext [pool ...] [--limit N]
"""
from __future__ import annotations

import base64
import hashlib
import json
import os
import re
import sys
import time
import unicodedata
from collections import Counter

import httpx
import pymupdf

from .common import POOLS, ROOT, open_doc, write_json
from .ocr import ocr_page

DISPATCHER = os.environ.get("LOCAL_LLM_DISPATCHER_URL", "http://127.0.0.1:11435")
MODEL = os.environ.get("STUDY_RETEXT_MODEL", "qwen3.5:9b")
DPI = 200
CACHE = ROOT / "var" / "llm-ocr"
PROMPT_VERSION = "v1"
PROMPT = ("この画像は日本の試験問題の一部です。画像内の文字を、行の順にそのまま書き起こしてください。"
          "図表の中の文字・枠の中の記号も含めます。説明や前置きは書かず、書き起こしたテキストだけを出力してください。")
MIN_PRECISION = 0.75
MIN_RECALL = 0.85


def norm(s: str) -> str:
    s = unicodedata.normalize("NFKC", s)
    s = re.sub(r"[|*#`]", "", s)  # 表をMarkdownで書いたときの記号
    return "".join(c for c in s if not c.isspace())


def cer(ref: str, hyp: str) -> float:
    a, b = norm(ref), norm(hyp)
    if not a:
        return 0.0 if not b else 1.0
    prev = list(range(len(b) + 1))
    for i, ca in enumerate(a, 1):
        cur = [i]
        for j, cb in enumerate(b, 1):
            cur.append(min(prev[j] + 1, cur[j - 1] + 1, prev[j - 1] + (ca != cb)))
        prev = cur
    return prev[-1] / len(a)


def bag(s: str) -> Counter:
    s = unicodedata.normalize("NFKC", s)
    return Counter(c for c in s if not c.isspace() and unicodedata.category(c)[0] not in "PSZ")


def decide(rec: dict) -> str:
    """キャッシュした1範囲の読みのうち、どちらを使うか。"""
    w, q = bag(rec["windows"]), bag(rec["qwen"])
    common = sum((w & q).values())
    precision = common / max(1, sum(q.values()))
    recall = common / max(1, sum(w.values()))
    return "qwen" if q and precision >= MIN_PRECISION and recall >= MIN_RECALL else "windows"


def clean(text: str) -> str:
    text = re.sub(r"^```[a-z]*\n?|\n?```$", "", text.strip())
    return text.strip()


def _qwen(png: bytes) -> str:
    body = {"model": MODEL, "stream": False, "think": False,
            "options": {"temperature": 0, "num_predict": 4096},
            "messages": [{"role": "user", "content": PROMPT, "images": [base64.b64encode(png).decode()]}]}
    for attempt in range(3):
        try:
            r = httpx.post(f"{DISPATCHER}/api/chat", json=body, headers={"X-LLM-Priority": "background"}, timeout=900)
            r.raise_for_status()
            return clean(r.json()["message"]["content"])
        except (httpx.HTTPError, ValueError, KeyError) as e:
            if attempt == 2:
                raise
            print(f"  retry {attempt + 1}: {e}", flush=True)
            time.sleep(30 * (attempt + 1))


def read_unit(page: pymupdf.Page, clip: pymupdf.Rect | None) -> dict:
    """1範囲（四択の切り抜き、または1ページ）を読む。キャッシュを使い、採否も決める。"""
    png = page.get_pixmap(dpi=DPI, clip=clip).tobytes("png")
    key = hashlib.sha256(png + f"{MODEL}|{PROMPT_VERSION}".encode()).hexdigest()[:24]
    path = CACHE / f"{key}.json"
    if path.exists():
        rec = json.loads(path.read_text("utf-8"))
        return {**rec, "use": decide(rec)}
    windows = "\n".join(l.text for l in ocr_page(page, DPI, clip))
    t = time.time()
    try:
        qwen = _qwen(png)
    except Exception as e:  # noqa: BLE001 — 読めない範囲は Windows OCR のまま（キャッシュしないので次の実行で読み直す）
        print(f"  skip（Windows OCRのまま）: {e}", flush=True)
        return {"qwen": "", "windows": windows, "use": "windows"}
    c = cer(windows, qwen)
    rec = {"qwen": qwen, "windows": windows, "cer_vs_windows": round(c, 4), "sec": round(time.time() - t, 1)}
    CACHE.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(rec, ensure_ascii=False), "utf-8")
    return {**rec, "use": decide(rec)}


def units(doc: pymupdf.Document, item: dict) -> list[tuple[pymupdf.Page, pymupdf.Rect | None]]:
    if "regions" in item:
        return [(doc[r["page"]], pymupdf.Rect(r["rect"])) for r in item["regions"]]
    return [(doc[p], None) for p in item.get("pages", [])]


def main(argv: list[str]) -> int:
    limit = int(argv[argv.index("--limit") + 1]) if "--limit" in argv else None
    only = {a for a in argv if a.startswith("ipa-")}
    done = 0
    # 四択（範囲が小さく速い）を先に、記述・論述のページ全体を後に読む
    pools = sorted((p for p in POOLS.iterdir() if p.is_dir() and (not only or p.name in only)),
                   key=lambda p: (not p.name.endswith(("am", "am1", "am2")), p.name))
    for pool_dir in pools:
        for f in sorted(pool_dir.glob("*.json"), reverse=True):
            if f.name == "fields.json":
                continue
            data = json.loads(f.read_text("utf-8"))
            if "question_doc" not in data:  # 生成プールなど原本PDFの無いもの
                continue
            doc = open_doc(data["question_doc"]["id"])
            changed = False
            stats = {"qwen": 0, "windows": 0}
            for it in data["items"]:
                us = units(doc, it)
                if not us or (limit is not None and done >= limit):
                    continue
                recs = [read_unit(pg, clip) for pg, clip in us]
                done += 1
                for r in recs:
                    stats[r["use"]] += 1
                text = "\n".join(r[r["use"]] for r in recs)
                uses = {r["use"] for r in recs}
                engine = MODEL if uses == {"qwen"} else "windows" if uses == {"windows"} else f"{MODEL}+windows"
                if it.get("ocr_text") != text or it.get("ocr_engine") != engine:
                    it["ocr_text"], it["ocr_engine"] = text, engine
                    changed = True
            if changed:
                write_json(f, data)
            print(f"{pool_dir.name} {f.stem} qwen={stats['qwen']} windows={stats['windows']}", flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
