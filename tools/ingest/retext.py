"""問題文のOCRテキスト（ocr_text）を、画像を読める LLM で読み直す。

取込み（mcq / pm）は Windows OCR で行の位置を求め、問の境目・切り抜き範囲・見出しを決める。位置を返さない
LLM はこの役には使えないため、ここで置き換えるのは保存するテキストだけ（AIへの文脈・分野推定・画面のOCR表示に使う）。
2026-12-06 の比較では、文字誤り率が Windows OCR 0.8〜7.1%、gpt-6-luna（low）0〜1.9%、qwen3.5:9b 0%（CONTEXT.md）。

- 読み手は2つ。ローカルの qwen3.5:9b（既定、`--engine qwen`）は1件ずつしか処理できず、記述のページ全体で
  1ページ約13秒かかる。Codex の gpt-6-luna（low、`--engine luna`）は並列に呼べる（`--workers N`、ChatGPT の利用枠を使う）。
  どちらで読んだ範囲もキャッシュを優先して使い、キャッシュの無い範囲だけを指定の読み手で読む。
- 四択は問の切り抜き範囲、記述・論述は問のページ全体を 200dpi で画像にして書き起こさせる。
- LLM が本文を作り変えたり落としたりしていないかを、同じ範囲の Windows OCR と文字の出現数で照らす。
  数式・プログラム・図表では Windows OCR の行順が崩れるため、並び順（文字誤り率）では比べない。
  LLM の文字のうち Windows にもある割合（適合率）< 0.75、または Windows の文字のうち LLM にもある割合
  （再現率）< 0.85 の範囲は Windows OCR のまま残す。記号・句読点・空白は数えない。
- 結果は範囲の画像ごとに var/llm-ocr/ へキャッシュする。取込みをやり直すと ocr_text は Windows OCR に戻るので、
  その後にこのツールを再実行する（キャッシュがあれば LLM は呼ばない）。
- 各問に ocr_engine を残す。使った読み手を "+" でつなぐ（例 "qwen3.5:9b"、"gpt-6-luna+qwen3.5:9b"、
  一部の範囲を Windows OCR のまま残したら末尾に "+windows"、全部 Windows OCR なら "windows"）。

  python -m tools.ingest.retext [pool ...] [--limit N] [--engine qwen|luna] [--workers N]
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
from concurrent.futures import ThreadPoolExecutor

import httpx
import pymupdf

from .common import POOLS, ROOT, open_doc, write_json
from .ocr import ocr_page

DISPATCHER = os.environ.get("LOCAL_LLM_DISPATCHER_URL", "http://127.0.0.1:11435")
MODEL = os.environ.get("STUDY_RETEXT_MODEL", "qwen3.5:9b")
LUNA_MODEL = os.environ.get("STUDY_RETEXT_CODEX_MODEL", "gpt-6-luna")
LUNA_EFFORT = os.environ.get("STUDY_RETEXT_CODEX_EFFORT", "low")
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
    """キャッシュした1範囲の読みのうち、LLM（"llm"）と Windows OCR（"windows"）のどちらを使うか。"""
    w, q = bag(rec["windows"]), bag(rec["text"])
    common = sum((w & q).values())
    precision = common / max(1, sum(q.values()))
    recall = common / max(1, sum(w.values()))
    return "llm" if q and precision >= MIN_PRECISION and recall >= MIN_RECALL else "windows"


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


def _luna(png: bytes) -> str:
    from app.ai.providers import PROVIDERS, ProviderError
    for attempt in range(3):
        try:
            return clean(PROVIDERS["codex"].generate("", [{"role": "user", "content": PROMPT}], images=[png],
                                                     codex={"model": LUNA_MODEL, "effort": LUNA_EFFORT}).text)
        except ProviderError as e:
            if attempt == 2:
                raise
            print(f"  retry {attempt + 1}: {e}", flush=True)
            time.sleep(30 * (attempt + 1))


ENGINES = {"qwen": (MODEL, _qwen), "luna": (LUNA_MODEL, _luna)}


def _cache_path(png: bytes, model: str):
    key = hashlib.sha256(png + f"{model}|{PROMPT_VERSION}".encode()).hexdigest()[:24]
    return CACHE / f"{key}.json"


def cached(png: bytes) -> dict | None:
    """どの読み手のキャッシュでも使う（Qwen を優先。比較で誤りが最も少なかったため）。"""
    for model, _ in (ENGINES["qwen"], ENGINES["luna"]):
        path = _cache_path(png, model)
        if path.exists():
            rec = json.loads(path.read_text("utf-8"))
            text = rec.get("text", rec.get("qwen", ""))  # 初版のキャッシュは Qwen の読みを "qwen" に持つ
            return {**rec, "text": text, "model": rec.get("model", model)}
    return None


def read_llm(png: bytes, windows: str, engine: str) -> dict | None:
    """キャッシュの無い1範囲を LLM で読んでキャッシュする。読めなければ None（次の実行で読み直す）。"""
    model, fn = ENGINES[engine]
    t = time.time()
    try:
        text = fn(png)
    except Exception as e:  # noqa: BLE001 — 読めない範囲は Windows OCR のまま
        print(f"  skip（Windows OCRのまま）: {e}", flush=True)
        return None
    rec = {"model": model, "text": text, "windows": windows, "cer_vs_windows": round(cer(windows, text), 4),
           "sec": round(time.time() - t, 1)}
    CACHE.mkdir(parents=True, exist_ok=True)
    _cache_path(png, model).write_text(json.dumps(rec, ensure_ascii=False), "utf-8")
    return rec


def units(doc: pymupdf.Document, item: dict) -> list[tuple[pymupdf.Page, pymupdf.Rect | None]]:
    if "regions" in item:
        return [(doc[r["page"]], pymupdf.Rect(r["rect"])) for r in item["regions"]]
    return [(doc[p], None) for p in item.get("pages", [])]


def engine_label(recs: list[dict]) -> str:
    models = sorted({r["model"] for r in recs if r["use"] == "llm"})
    if not models:
        return "windows"
    return "+".join(models) + ("+windows" if any(r["use"] == "windows" for r in recs) else "")


def main(argv: list[str]) -> int:
    limit = int(argv[argv.index("--limit") + 1]) if "--limit" in argv else None
    engine = argv[argv.index("--engine") + 1] if "--engine" in argv else "qwen"
    workers = int(argv[argv.index("--workers") + 1]) if "--workers" in argv else 1
    only = {a for a in argv if a.startswith("ipa-")}
    done = 0
    # 四択（範囲が小さく速い）を先に、記述・論述のページ全体を後に読む
    pools = sorted((p for p in POOLS.iterdir() if p.is_dir() and (not only or p.name in only)),
                   key=lambda p: (not p.name.endswith(("am", "am1", "am2")), p.name))
    with ThreadPoolExecutor(max_workers=workers) as pool:
        for pool_dir in pools:
            for f in sorted(pool_dir.glob("*.json"), reverse=True):
                if f.name == "fields.json":
                    continue
                data = json.loads(f.read_text("utf-8"))
                if "question_doc" not in data:  # 生成プールなど原本PDFの無いもの
                    continue
                doc = open_doc(data["question_doc"]["id"])
                # 画像化と Windows OCR はこのスレッドで順に行い、キャッシュの無い範囲の LLM 呼び出しだけを並列にする
                plan = []  # (item, [(rec or None, png, windows)])
                for it in data["items"]:
                    us = units(doc, it)
                    if not us or (limit is not None and done >= limit):
                        continue
                    done += 1
                    rows = []
                    for pg, clip in us:
                        png = pg.get_pixmap(dpi=DPI, clip=clip).tobytes("png")
                        rec = cached(png)
                        rows.append([rec, png, None if rec else "\n".join(l.text for l in ocr_page(pg, DPI, clip))])
                    plan.append((it, rows))
                todo = [row for _, rows in plan for row in rows if row[0] is None]
                for row, rec in zip(todo, pool.map(lambda r: read_llm(r[1], r[2], engine), todo)):
                    row[0] = rec or {"model": "windows", "text": "", "windows": row[2]}
                changed = False
                stats = Counter()
                for it, rows in plan:
                    recs = [{**r, "use": decide(r)} for r, _, _ in rows]
                    for r in recs:
                        stats[r["model"] if r["use"] == "llm" else "windows"] += 1
                    text = "\n".join(r["text"] if r["use"] == "llm" else r["windows"] for r in recs)
                    label = engine_label(recs)
                    if it.get("ocr_text") != text or it.get("ocr_engine") != label:
                        it["ocr_text"], it["ocr_engine"] = text, label
                        changed = True
                if changed:
                    write_json(f, data)
                print(f"{pool_dir.name} {f.stem} new={len(todo)} " + " ".join(f"{k}={v}" for k, v in sorted(stats.items())),
                      flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
