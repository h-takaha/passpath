"""四択問題の分野（IPA出題範囲の中分類）を Codex（gpt-6-luna, 推論 low）で推定する。

IPAの解答例には分野が載っていないため、分類は推定であり provenance="estimated" として保存する。
1) 冊子の問を最大40問ずつまとめて渡し、問ごとに問われている概念と中分類の候補上位3を返させる（raw に保存）。
   OCRの誤読を含む本文でも、前後の問を手がかりに読める。ローカル qwen3.5:9b の1問ずつの推定より妥当だった
   （2026-12-06 の比較: 食い違った23問のうち約19問で Luna が妥当。CONTEXT.md）。
2) 出題順が分かっている冊子（午前Ⅰ・応用情報は中分類の番号順、ST/SC午前Ⅱは重点分野が先）は、
   「出題順で後戻りしない列」のうち候補順位との一致が最大のものを動的計画法で選ぶ。出題順を確かめていない
   高度午前Ⅱは候補の1位をそのまま使う。
既に候補を取得済みの問は呼ばない（--force で取り直す）。ChatGPTの利用枠を使う（1回で最大40問）。

  python -m tools.ingest.classify [pool ...] [--limit N] [--force]
"""
from __future__ import annotations

import json
import os
import re
import sys
import time

import yaml

from .common import POOLS, ROOT, write_json

MODEL = os.environ.get("STUDY_CLASSIFY_MODEL", "gpt-6-luna")
EFFORT = os.environ.get("STUDY_CLASSIFY_EFFORT", "low")
METHOD = "luna-batch-v1"
CHUNK = 40
TAXONOMY = yaml.safe_load((ROOT / "content" / "taxonomies" / "ipa-ccsf.yaml").read_text("utf-8"))
FIELDS = {f["id"]: f for g in TAXONOMY["groups"] for f in g["fields"]}
RANK_SCORE = (3, 2, 1)
NUMERIC = sorted(FIELDS)
# 冊子内の出題順（中分類の並び）。ここに無いプールは出題順の制約をかけない。
POOL_ORDER = {
    "ipa-koudo-am1": NUMERIC,
    "ipa-ap-am": NUMERIC,
    # ST午前Ⅱは重点分野のストラテジ系（17〜23）が先で、その後にセキュリティ等が続く（例: 令和7年度 問23〜25）
    "ipa-st-am2": [f"{n:02d}" for n in range(17, 24)] + [f"{n:02d}" for n in range(1, 17)],
    # SC午前Ⅱは重点分野のセキュリティ（11）が先、次にネットワーク（10）、その後は番号順（DB・開発・監査など）
    "ipa-sc-am2": ["11", "10"] + [f"{n:02d}" for n in range(1, 24) if n not in (10, 11)],
}

PROMPT = """IPA情報処理技術者試験の四肢択一問題を分類します。各問のテキストはOCRで読み取ったもので誤読を含みます。
出題範囲（中分類。先頭は番号）:
{fields}

各問について、問うている知識・概念（15字以内）と、属する中分類の番号を可能性の高い順に3つ答えてください。
出力はJSONだけ: {{"items": [{{"no": <問番号>, "topic": "<概念>", "candidates": ["<番号>", "<番号>", "<番号>"]}}, ...]}}

{questions}"""


def _to_field(name: str) -> str | None:
    """中分類の番号・名称（または主な内容に含まれる語）を番号にする。"""
    name = str(name).strip()
    if name.isdigit() and name.zfill(2) in FIELDS:
        return name.zfill(2)
    for k, f in FIELDS.items():
        if name == f["name"]:
            return k
    for k, f in FIELDS.items():
        if name and (name in f["desc"] or f["name"] in name):
            return k
    return None


def ask(items: list[dict]) -> dict[str, dict]:
    """冊子の問（最大 CHUNK 問）をまとめて Codex に渡し、問番号→{candidates, topic, method} を返す。"""
    from app.ai.providers import PROVIDERS

    fields = "\n".join(f"{k} {f['name']}: {f['desc']}" for k, f in FIELDS.items())
    questions = "\n\n".join(f"### 問{it['no']}\n{it['ocr_text'][:900]}" for it in items)
    r = PROVIDERS["codex"].generate("", [{"role": "user", "content": PROMPT.format(fields=fields, questions=questions)}],
                                    codex={"model": MODEL, "effort": EFFORT})
    m = re.search(r"\{.*\}", r.text, re.S)
    if not m:
        raise ValueError(f"JSONがない: {r.text[:200]}")
    out = {}
    for x in json.loads(m[0]).get("items", []):
        cands = []
        for c in x.get("candidates", []):
            fid = _to_field(c)
            if fid and fid not in cands:
                cands.append(fid)
        if cands:
            no = re.sub(r"\D", "", str(x.get("no", ""))).lstrip("0")  # 1 / "1" / "問1" / "01" のどれでも
            out[no] = {"candidates": cands[:3], "topic": str(x.get("topic", ""))[:30], "method": METHOD}
    return out


def monotone_fields(cand_lists: list[list[str]], order: list[str] | None = None) -> list[str]:
    """出題順（order）で後戻りしない列のうち、候補順位スコアの合計が最大のものを返す。"""
    ids = order or NUMERIC
    n = len(cand_lists)
    score = [[0] * len(ids) for _ in range(n)]
    for i, cands in enumerate(cand_lists):
        for r, c in enumerate(cands):
            score[i][ids.index(c)] = RANK_SCORE[r]
    best = [[0] * len(ids) for _ in range(n)]
    back = [[0] * len(ids) for _ in range(n)]
    for i in range(n):
        for j in range(len(ids)):
            if i == 0:
                best[i][j] = score[i][j]
                continue
            k = max(range(j + 1), key=lambda k: best[i - 1][k])
            best[i][j] = best[i - 1][k] + score[i][j]
            back[i][j] = k
    j = max(range(len(ids)), key=lambda j: best[n - 1][j])
    out = [""] * n
    for i in range(n - 1, -1, -1):
        out[i] = ids[j]
        j = back[i][j]
    return out


def main(argv: list[str]) -> int:
    limit = int(argv[argv.index("--limit") + 1]) if "--limit" in argv else None
    force = "--force" in argv
    only = {a for a in argv if a.startswith("ipa-")}
    calls = 0
    for pool_dir in sorted(POOLS.iterdir()):
        if only and pool_dir.name not in only:
            continue
        files = [p for p in sorted(pool_dir.glob("*.json"), reverse=True) if p.name != "fields.json"]
        if not files or json.loads(files[0].read_text("utf-8")).get("format") != "mcq4":
            continue
        out_path = pool_dir / "fields.json"
        store = json.loads(out_path.read_text("utf-8")) if out_path.exists() else {}
        store.setdefault("raw", {})
        order = POOL_ORDER.get(pool_dir.name)
        store.update({"taxonomy": TAXONOMY["id"], "provenance": "estimated",
                      "method": f"codex:{MODEL} {EFFORT} 冊子単位で概念と中分類top-3"
                                + (" + 冊子内の出題順制約" if order else "（候補1位）"), "items": {}})
        for f in files:
            items = json.loads(f.read_text("utf-8"))["items"]
            todo = [it for it in items if force or (store["raw"].get(it["id"]) or {}).get("method") != METHOD]
            for k in range(0, len(todo), CHUNK):
                if limit is not None and calls >= limit:
                    break
                chunk = todo[k:k + CHUNK]
                t = time.time()
                try:
                    got = ask(chunk)
                except Exception as e:  # noqa: BLE001 — 分類できない問は未分類のまま残す
                    print("skip", f.parent.name, f.stem, e, flush=True)
                    continue
                calls += 1
                for it in chunk:
                    if str(it["no"]) in got:
                        store["raw"][it["id"]] = got[str(it["no"])]
                missing = [it["no"] for it in chunk if str(it["no"]) not in got]
                print(f"{pool_dir.name} {f.stem} {len(got)}/{len(chunk)}問 {time.time() - t:.0f}s"
                      + (f" 欠け={missing}" if missing else ""), flush=True)
                write_json(out_path, store)
            if all((store["raw"].get(it["id"]) or {}).get("method") == METHOD for it in items):
                cands = [store["raw"][it["id"]]["candidates"] for it in items]
                fields = monotone_fields(cands, order) if order else [c[0] for c in cands]
                for it, fid in zip(items, fields):
                    store["items"][it["id"]] = {"field": fid, "topic": store["raw"][it["id"]]["topic"]}
        # 取り直した問の古い候補（ローカルLLMの topic-v2）は残さない
        store["raw"] = {k: v for k, v in store["raw"].items() if v.get("method") == METHOD}
        write_json(out_path, store)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
