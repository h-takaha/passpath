"""四択問題の分野（IPA出題範囲の中分類）をローカルLLMで推定する。

IPAの解答例には分野が載っていないため、分類は推定であり provenance="estimated" として保存する。
1) 各問のOCRテキストから、ローカルLLMに中分類の候補を上位3つ挙げさせる（raw に保存）。
2) IPAの午前問題は出題範囲の順（中分類の番号順）に並ぶため、冊子ごとに「番号が減らない列」のうち
   候補順位との一致が最大になるものを動的計画法で選び、最終の field とする。
既に候補を取得済みの問はLLMを呼ばない（--force で取り直す）。

  python -m tools.ingest.classify [--limit N] [--force]
"""
from __future__ import annotations

import json
import os
import sys
import time

import httpx
import yaml

from .common import POOLS, ROOT, write_json

DISPATCHER = os.environ.get("LOCAL_LLM_DISPATCHER_URL", "http://127.0.0.1:11435")
MODEL = os.environ.get("STUDY_CLASSIFY_MODEL", "qwen3.5:9b")
TAXONOMY = yaml.safe_load((ROOT / "content" / "taxonomies" / "ipa-ccsf.yaml").read_text("utf-8"))
FIELDS = {f["id"]: f for g in TAXONOMY["groups"] for f in g["fields"]}
RANK_SCORE = (3, 2, 1)
# 冊子内の出題順（中分類の並び）。既定は番号順。ST午前Ⅱは重点分野のストラテジ系（17〜23）が先で、
# その後にセキュリティ等のテクノロジ・マネジメント系が続く（例: 令和7年度 問23〜25）。
POOL_ORDER = {
    "ipa-st-am2": [f"{n:02d}" for n in range(17, 24)] + [f"{n:02d}" for n in range(1, 17)],
    # SC午前Ⅱは重点分野のセキュリティ（11）が先、次にネットワーク（10）、その後は番号順（DB・開発・監査など）
    "ipa-sc-am2": ["11", "10"] + [f"{n:02d}" for n in range(1, 24) if n not in (10, 11)],
}

TOPIC_PROMPT = """次はIPA情報処理技術者試験の四肢択一問題をOCRで読み取ったテキストです（誤読を含みます）。
この問題が問うている知識・概念を15字以内で答えてください。JSONだけで: {{"topic": "<概念>"}}

問題:
{text}"""

FIELD_PROMPT = """IPA情報処理技術者試験の出題範囲（中分類）の一覧です。
{fields}

「{topic}」という知識は、どの中分類に属しますか。可能性の高い順に名称を3つ、一覧の表記どおりにJSONで答えてください:
{{"candidates": ["<名称>", "<名称>", "<名称>"]}}"""


def _chat(client: httpx.Client, prompt: str) -> dict:
    body = {"model": MODEL, "stream": False, "think": False, "format": "json", "options": {"temperature": 0},
            "messages": [{"role": "user", "content": prompt}]}
    r = client.post(f"{DISPATCHER}/api/chat", json=body, headers={"X-LLM-Priority": "background"}, timeout=600)
    r.raise_for_status()
    return json.loads(r.json()["message"]["content"])


def _to_field(name: str) -> str | None:
    """中分類名（または主な内容に含まれる語）を番号にする。"""
    name = str(name).strip()
    for k, f in FIELDS.items():
        if name == f["name"]:
            return k
    for k, f in FIELDS.items():
        if name and (name in f["desc"] or f["name"] in name):
            return k
    return None


def ask(client: httpx.Client, text: str, topic: str | None = None) -> dict:
    """2段階: OCRテキストから問われている概念（topic）を取り出し、topic を中分類に当てる。
    OCRの雑音が多い本文を直接23分類させるより、短い概念名で分類させる方が安定する。"""
    if not topic:
        topic = str(_chat(client, TOPIC_PROMPT.format(text=text[:1500])).get("topic", ""))[:30]
    out = _chat(client, FIELD_PROMPT.format(
        fields="\n".join(f"{f['name']}: {f['desc']}" for f in FIELDS.values()), topic=topic))
    cands = []
    for c in out.get("candidates", []):
        fid = _to_field(c)
        if fid and fid not in cands:
            cands.append(fid)
    if not cands:
        raise ValueError(f"no valid candidate: {out}")
    return {"candidates": cands[:3], "topic": topic, "method": "topic-v2"}


def monotone_fields(cand_lists: list[list[str]], order: list[str] | None = None) -> list[str]:
    """出題順（order）で後戻りしない列のうち、候補順位スコアの合計が最大のものを返す。"""
    ids = order or sorted(FIELDS)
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
    asked = 0
    with httpx.Client() as client:
        for pool_dir in sorted(POOLS.iterdir()):
            files = [p for p in sorted(pool_dir.glob("*.json"), reverse=True) if p.name != "fields.json"]
            if not files or json.loads(files[0].read_text("utf-8")).get("format") != "mcq4":
                continue
            out_path = pool_dir / "fields.json"
            store = json.loads(out_path.read_text("utf-8")) if out_path.exists() else {}
            store.setdefault("raw", {})
            store.update({"taxonomy": TAXONOMY["id"], "provenance": "estimated",
                          "method": f"local-llm:{MODEL} 概念抽出→中分類top-3 + 冊子内の出題順制約", "items": {}})
            for f in files:
                items = json.loads(f.read_text("utf-8"))["items"]
                for it in items:
                    prev = store["raw"].get(it["id"])
                    if (prev and prev.get("method") == "topic-v2" and not force) or (limit and asked >= limit):
                        continue
                    t = time.time()
                    try:
                        store["raw"][it["id"]] = ask(client, it["ocr_text"], (prev or {}).get("topic"))
                    except Exception as e:  # noqa: BLE001 — 分類できない問は未分類のまま残す
                        print("skip", it["id"], e, flush=True)
                        continue
                    asked += 1
                    print(it["id"], store["raw"][it["id"]], f"{time.time() - t:.1f}s", flush=True)
                    if asked % 20 == 0:
                        write_json(out_path, store)
                if all((store["raw"].get(it["id"]) or {}).get("method") == "topic-v2" for it in items):
                    fields = monotone_fields([store["raw"][it["id"]]["candidates"] for it in items],
                                             POOL_ORDER.get(pool_dir.name))
                    for it, fid in zip(items, fields):
                        store["items"][it["id"]] = {"field": fid, "topic": store["raw"][it["id"]]["topic"]}
            write_json(out_path, store)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
