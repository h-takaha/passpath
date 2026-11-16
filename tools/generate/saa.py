"""AWS SAA-C03 の生成問題を作る: 生成 → 根拠の照合 → 確認シート → 記録。

  python -m tools.generate.saa generate --batch 2026g01 --count 10   # 候補を作って照合（Codex・ChatGPTの利用枠）
  python -m tools.generate.saa status --batch 2026g01                 # 候補の状態
  python -m tools.generate.saa sheet --batch 2026g01                  # 確認シート（HTML）を作る（点検するAIが読む）
  python -m tools.generate.saa record-review --batch 2026g01 --accept c01,c03 --reviewer claude-opus-5-5
                                                                      # 点検で通した候補だけを教材へ
  python -m tools.generate.saa reported --db var/study.db              # 学習者が通報した問題（DBは読み取り専用）
  python -m tools.generate.saa blueprint                               # 設計表（195問の論点）の埋まり具合と重複

論点は設計表 tools/generate/saa_blueprint.json の空いたものから選び、record-review が埋める。
候補・照合の記録・確認シートは var/gen/<batch>/（git管理外）に置き、content/ には書かない。
content/pools/aws-saa-gen/<batch>.json へ書くのは record-review だけで、利用者が --accept で名指しした、
照合に通った候補に限る。点検は生成・照合（Codex）とは別のAIが行い、点検者を review.reviewer に残す
（学習者は正誤を判断できないため人の目視確認は求めない）。設計は docs/aws-saa.md、ルールは DESIGN.md「生成プール」。
"""
from __future__ import annotations

import argparse
import html
import json
import random
import re
import sys
from datetime import datetime, timezone
from pathlib import Path

from app.ai.providers import CodexProvider, ProviderError
from app.content.catalog import CONTENT, GENERATED, Catalog, normalize_choice
from app.content.generated import review_hash

from . import pages, prompts

ROOT = Path(__file__).resolve().parents[2]
GEN = ROOT / "var" / "gen"
POOL_DIR = CONTENT / "pools" / "aws-saa-gen"
TAXONOMY = "aws-saa-c03"
BATCH_RE = re.compile(r"\d{4}g\d{2}")
# 195問（本番3回分）の論点を先に決めた設計表。generate はここの空いた論点から作り、record-review が埋める
BLUEPRINT = Path(__file__).resolve().parent / "saa_blueprint.json"


def now() -> str:
    return datetime.now(timezone.utc).astimezone().isoformat(timespec="seconds")


# --- 出題計画 ----------------------------------------------------------------------------
def plan_tasks(taxonomy: dict, count: int, seed: str) -> list[dict]:
    """分野の配点（weight）に比例して問数を割り振り、分野の中ではタスクを順に回す。"""
    groups = taxonomy["groups"]
    total = sum(g["weight"] for g in groups)
    exact = [count * g["weight"] / total for g in groups]
    quota = [int(x) for x in exact]
    for k in sorted(range(len(groups)), key=lambda k: exact[k] - quota[k], reverse=True)[: count - sum(quota)]:
        quota[k] += 1
    slots = []
    for g, q in zip(groups, quota):
        for k in range(q):
            f = g["fields"][k % len(g["fields"])]
            slots.append({"group": g["name"], "task": f["id"], "task_name": f["name"], "task_desc": f.get("desc", "")})
    random.Random(seed).shuffle(slots)
    return slots


# --- 設計表（195問の論点） ------------------------------------------------------------------
def load_blueprint() -> dict | None:
    return json.loads(BLUEPRINT.read_text("utf-8")) if BLUEPRINT.exists() else None


def save_blueprint(bp: dict) -> None:
    BLUEPRINT.write_text(json.dumps(bp, ensure_ascii=False, indent=1) + "\n", "utf-8")


def plan_blueprint(bp: dict, taxonomy: dict, count: int) -> list[dict]:
    """設計表のうちまだ問題の無い論点から count 個を選ぶ。埋まった割合が最も低いタスクから順に1つずつ取り、
    分野・タスクが偏らないようにする。同じ設計表なら同じ結果になる。"""
    fields = {f["id"]: (g, f) for g in taxonomy["groups"] for f in g["fields"]}
    by_task: dict[str, list[dict]] = {}
    for s in bp["slots"]:
        by_task.setdefault(s["task"], []).append(s)
    target = {t: len(v) for t, v in by_task.items()}
    filled = {t: sum(1 for s in v if s.get("items")) for t, v in by_task.items()}
    open_ = {t: [s for s in v if not s.get("items")] for t, v in by_task.items()}
    order = list(fields)
    out = []
    while len(out) < count:
        ready = [t for t in order if open_.get(t)]
        if not ready:
            break
        t = min(ready, key=lambda t: (filled[t] / target[t], order.index(t)))
        s = open_[t].pop(0)
        filled[t] += 1
        g, f = fields[t]
        out.append({"group": g["name"], "task": t, "task_name": f["name"], "task_desc": f.get("desc", ""),
                    "blueprint": s["id"], "topic": s["topic"], "point": s["point"],
                    "services": s.get("services", []), "select": s["select"], "docs": s.get("docs", [])})
    return out


def focus(slot: dict) -> str:
    if not slot.get("blueprint"):
        return ""
    docs = prompts.FOCUS_DOCS.format(urls="\n".join(f"- {u}" for u in slot["docs"])) if slot.get("docs") else ""
    return prompts.FOCUS.format(id=slot["blueprint"], topic=slot["topic"], point=slot["point"],
                                services="、".join(slot.get("services") or []) or "（指定なし）") + docs


# --- 候補の保存 --------------------------------------------------------------------------
def batch_dir(batch: str) -> Path:
    if not BATCH_RE.fullmatch(batch):
        raise SystemExit(f"--batch は 2026g01 の形で指定してください: {batch}")
    return GEN / batch


def load(batch: str) -> dict:
    p = batch_dir(batch) / "candidates.json"
    return json.loads(p.read_text("utf-8")) if p.exists() else {"batch": batch, "candidates": []}


def save(batch: str, data: dict) -> None:
    d = batch_dir(batch)
    d.mkdir(parents=True, exist_ok=True)
    (d / "candidates.json").write_text(json.dumps(data, ensure_ascii=False, indent=1) + "\n", "utf-8")


def parse_json(text: str) -> dict:
    m = re.search(r"\{.*\}", text, re.S)
    if not m:
        raise ValueError("JSONが見つかりません")
    return json.loads(m.group(0))


# --- 形の検査 ----------------------------------------------------------------------------
def check_shape(item: dict, select: int) -> list[str]:
    """候補の形の検査。問題があれば理由を返す（教材の検査 Catalog._check_generated と同じ条件＋生成時の条件）。"""
    errs = []
    item = {"format": "mcqx", **item}
    try:
        Catalog._check_generated(Path("candidate"), {"id": "candidate", "no": 0, "generated": {}, **item, "verified": False})
    except (ValueError, KeyError, TypeError) as e:
        return [str(e)]
    keys = [c["key"] for c in item["choices"]]
    if keys != list("ABCDE"[: len(keys)]) or len(keys) != (4 if select == 1 else 5):
        errs.append(f"選択肢の数・キーが形式と合わない: {keys}")
    if item["select"] != select:
        errs.append(f"選ぶ数が指定と違う: {item['select']}")
    rat = {r.get("key"): r for r in item.get("rationale", [])}
    if set(rat) != set(keys):
        errs.append("rationale が全選択肢についていない")
    elif {k for k, r in rat.items() if r.get("correct")} != set(normalize_choice(item, item["answer"]).split(",")):
        errs.append("rationale の正誤が正答と食い違う")
    if not all(pages.allowed(s.get("url", "")) for s in item["sources"]):
        errs.append("根拠URLがAWS公式ドキュメントでない")
    return errs


# --- 生成と照合 --------------------------------------------------------------------------
def generate_one(provider, slot: dict, select: int, avoid: list[str], codex: dict) -> tuple[dict, str]:
    prompt = prompts.GENERATE.format(
        group=slot["group"], task=slot["task"], task_name=slot["task_name"], task_desc=slot["task_desc"],
        focus=focus(slot), form=prompts.FORM_SINGLE if select == 1 else prompts.FORM_MULTI,
        avoid="\n".join(f"- {t}" for t in avoid[-60:]) or "（なし）")
    r = provider.generate(prompts.SYSTEM, [{"role": "user", "content": prompt}], codex=codex)
    d = parse_json(r.text)
    item = {"task": slot["task"], "topic": str(d.get("topic", ""))[:60], "stem": d["stem"], "choices": d["choices"],
            "answer": sorted(d["answer"]) if isinstance(d["answer"], list) else [d["answer"]],
            "select": int(d["select"]), "rationale": d["rationale"], "sources": d["sources"][:3]}
    return item, r.model


def revise_one(provider, slot: dict, select: int, item: dict, grounding: dict, codex: dict) -> tuple[dict, str]:
    """照合で落ちた候補を、検証者の指摘を渡して作り直させる（照合の基準は緩めない）。"""
    form = prompts.FORM_SINGLE if select == 1 else prompts.FORM_MULTI
    first = prompts.GENERATE.format(group=slot["group"], task=slot["task"], task_name=slot["task_name"],
                                    task_desc=slot["task_desc"], focus=focus(slot), form=form, avoid="（なし）")
    keep = ("topic", "stem", "choices", "answer", "select", "rationale", "sources")
    revise = prompts.REVISE.format(
        task=slot["task"], form=form,
        topic_rule=prompts.TOPIC_KEEP.format(id=slot["blueprint"], topic=slot["topic"]) if slot.get("blueprint")
        else prompts.TOPIC_FREE,
        item=json.dumps({k: item[k] for k in keep}, ensure_ascii=False, indent=1),
        verdict=grounding.get("verdict"), summary=grounding.get("summary", ""),
        notes="\n".join(f"- {c.get('key')}: {'OK' if c.get('ok') else 'NG'} {c.get('note', '')}"
                        for c in grounding.get("choices", [])))
    r = provider.generate(prompts.SYSTEM, [{"role": "user", "content": first},
                                           {"role": "assistant", "content": json.dumps({k: item[k] for k in keep}, ensure_ascii=False)},
                                           {"role": "user", "content": revise}], codex=codex)
    d = parse_json(r.text)
    new = {"task": slot["task"], "topic": str(d.get("topic", ""))[:60], "stem": d["stem"], "choices": d["choices"],
           "answer": sorted(d["answer"]) if isinstance(d["answer"], list) else [d["answer"]],
           "select": int(d["select"]), "rationale": d["rationale"], "sources": d["sources"][:3]}
    return new, r.model


def ground_one(provider, item: dict, codex: dict) -> dict:
    """根拠ページを取得し、生成とは別の呼出しで照合する。引用が本文に実在するかはここで確かめる。"""
    got = []
    for s in item["sources"]:
        got.append(pages.fetch(s["url"]))  # 取得できない根拠は PageError（候補を落とす）
    body = "\n\n".join(f"=== {p['url']} ===\n{p['text'][:pages.MAX_CHARS]}" for p in got)
    prompt = prompts.GROUND.format(
        stem=item["stem"], choices="\n".join(f"{c['key']}. {c['text']}" for c in item["choices"]),
        answer=",".join(item["answer"]), select=item["select"],
        rationale="\n".join(f"{r['key']}: {'正' if r['correct'] else '誤'} / {r['claim']} / {r['reason']}" for r in item["rationale"]),
        pages=body)
    r = provider.generate(prompts.SYSTEM.replace("出題者", "検証者"), [{"role": "user", "content": prompt}], codex=codex)
    g = parse_json(r.text)
    texts = {p["url"]: p["text"] for p in got}
    evidence = []
    for e in g.get("evidence") or []:
        url, quote = e.get("url", ""), e.get("quote", "")
        found = quote_found(quote, texts.get(url)) or any(quote_found(quote, t) for t in texts.values())
        evidence.append({"url": url, "quote": quote, "found": found})
    choices = {c.get("key"): c for c in g.get("choices") or []}
    keys = [c["key"] for c in item["choices"]]
    reasons = []
    if g.get("verdict") != "supported":
        reasons.append(f"判定が {g.get('verdict')}")
    if not g.get("answer_supported"):
        reasons.append("正答が本文で裏付けられない")
    if not g.get("unique_answer"):
        reasons.append("正答が一つに決まらない")
    if set(choices) != set(keys) or not all(choices[k].get("ok") for k in keys):
        bad = [k for k in keys if not (choices.get(k) or {}).get("ok")]
        reasons.append(f"選択肢の判断が本文と合わない: {','.join(bad)}")
    if not any(e["found"] for e in evidence):
        reasons.append("本文に実在する引用がない")
    return {"model": r.model, "prompt_version": prompts.PROMPT_VERSION, "at": now(), "verdict": g.get("verdict"),
            "summary": g.get("summary", ""), "choices": list(choices.values()), "evidence": evidence,
            "pages": [{"url": p["url"], "final_url": p["final_url"], "sha256": p["sha256"], "retrieved_at": p["retrieved_at"]}
                      for p in got],
            "passed": not reasons, "reasons": reasons}


def quote_found(quote: str, text: str | None) -> bool:
    return bool(text) and pages.quote_in(quote, text)


def snapshot(c: dict) -> dict:
    """作り直す前の候補の記録（確認シートと後の検証のため残す）。"""
    return {k: c.get(k) for k in ("item", "generated", "grounding", "status", "reasons")}


def existing_topics() -> list[str]:
    out = []
    for f in sorted(POOL_DIR.glob("*.json")):
        out += [i.get("topic", "") for i in json.loads(f.read_text("utf-8"))["items"]]
    return [t for t in out if t]


def cmd_generate(a) -> int:
    import yaml
    taxonomy = yaml.safe_load((CONTENT / "taxonomies" / f"{TAXONOMY}.yaml").read_text("utf-8"))
    data = load(a.batch)
    data.setdefault("created_at", now())
    # 計画は最初の実行で決めて保存する（記録で設計表が埋まっても、再実行で同じ候補を続きから作る）
    if not data.get("plan"):
        bp = load_blueprint()
        data["plan"] = plan_blueprint(bp, taxonomy, a.count) if bp else plan_tasks(taxonomy, a.count, a.batch)
        if not data["plan"]:
            raise SystemExit("設計表の論点はすべて埋まっています")
        save(a.batch, data)
    slots = data["plan"]
    provider = CodexProvider()
    codex = {"model": a.model, "effort": a.effort}
    rng = random.Random(a.batch + "select")
    avoid = existing_topics() + [c["item"]["topic"] for c in data["candidates"] if c.get("item")]
    for k, slot in enumerate(slots, start=1):
        cid = f"c{k:02d}"
        select = 2 if rng.random() < a.multi_ratio else 1  # 再実行でも同じ並びになるよう毎回引く
        select = slot.get("select") or select  # 設計表の論点は選ぶ数も決まっている
        prev = next((c for c in data["candidates"] if c["id"] == cid), None)
        if prev and not (a.redo and prev["status"] != "grounded"):
            continue  # 作成済みは飛ばす（--redo のときは照合に通っていない候補だけ作り直す）
        cand = {"id": cid, "slot": slot, "select": select, "status": "error", "reasons": [],
                "history": list((prev or {}).get("history", []))}
        base = None  # 作り直しの元にする (item, grounding)
        if prev and prev.get("item") and prev.get("grounding"):
            base = (prev["item"], prev["grounding"])
            cand["history"].append(snapshot(prev))
        try:
            for attempt in range(1 + a.revisions):
                if base is None:
                    print(f"[{cid}] タスク{slot['task']} {'複数選択' if select > 1 else '単一選択'} を生成中…", flush=True)
                    item, model = generate_one(provider, slot, select, avoid, codex)
                else:
                    print(f"[{cid}] 照合の指摘を渡して作り直し中…", flush=True)
                    item, model = revise_one(provider, slot, select, base[0], base[1], codex)
                cand.pop("grounding", None)
                cand["item"] = item
                cand["generated"] = {"provider": provider.name, "model": model, "at": now(),
                                     "prompt_version": prompts.PROMPT_VERSION, "revision": len(cand["history"])}
                errs = check_shape(item, select)
                if errs:
                    cand.update(status="rejected", reasons=errs)
                    break
                print(f"[{cid}] 「{item['topic']}」を照合中…", flush=True)
                g = ground_one(provider, item, codex)
                cand["grounding"] = g
                cand.update(status="grounded" if g["passed"] else "rejected", reasons=g["reasons"])
                if g["passed"] or attempt == a.revisions:
                    break
                cand["history"].append(snapshot(cand))
                base = (item, g)
            if cand.get("item"):
                avoid.append(cand["item"]["topic"])
        except (ProviderError, pages.PageError, ValueError, KeyError, TypeError) as e:
            cand.update(status="rejected" if isinstance(e, pages.PageError) else "error", reasons=[str(e)[:400]])
        data["candidates"] = sorted([c for c in data["candidates"] if c["id"] != cid] + [cand], key=lambda c: c["id"])
        save(a.batch, data)
        print(f"[{cid}] {cand['status']}" + (f": {'; '.join(cand['reasons'])}" if cand["reasons"] else ""), flush=True)
    return cmd_status(a)


def cmd_status(a) -> int:
    data = load(a.batch)
    for c in data["candidates"]:
        it = c.get("item") or {}
        print(f"{c['id']} {c['status']:9} タスク{c['slot']['task']} {it.get('topic', '')} {'; '.join(c.get('reasons', []))}")
    n = {s: sum(c["status"] == s for c in data["candidates"]) for s in ("grounded", "rejected", "error")}
    print(f"照合に通った {n['grounded']} / 落とした {n['rejected']} / エラー {n['error']}（全 {len(data['candidates'])}）")
    return 0


# --- 確認シート --------------------------------------------------------------------------
SHEET_CSS = """body{font-family:system-ui,'Yu Gothic UI',sans-serif;max-width:920px;margin:24px auto;padding:0 16px;line-height:1.7;color:#1d2433}
.c{border:1px solid #d6dbe4;border-radius:10px;padding:14px 16px;margin:16px 0}.ok{border-left:6px solid #2e7d32}.ng{border-left:6px solid #b3261e;opacity:.75}
h2{font-size:1.05rem;margin:0 0 6px}.meta{color:#5b6475;font-size:.85rem}.stem{white-space:pre-wrap;background:#f5f7fa;padding:10px;border-radius:8px}
ol{list-style:none;padding:0}li{margin:4px 0}.ans{font-weight:700;color:#2e7d32}table{border-collapse:collapse;width:100%;font-size:.9rem}
td{border-top:1px solid #e3e7ee;padding:4px 6px;vertical-align:top}.q{font-family:ui-monospace,monospace;font-size:.85rem}.found{color:#2e7d32}.missing{color:#b3261e}
.check{background:#fff8e1;padding:8px 10px;border-radius:8px;font-size:.9rem}"""


def cmd_sheet(a) -> int:
    data = load(a.batch)
    e = html.escape
    parts = [f"<!doctype html><meta charset=utf-8><title>確認シート {e(a.batch)}</title><style>{SHEET_CSS}</style>",
             f"<h1>生成問題の確認シート（{e(a.batch)}）</h1>",
             "<p class=check>点検するAI（生成・照合とは別のもの）が見ること: 問題として成り立つか（正答が一つに決まる・"
             "選ぶ数が書いてある・場面と要件が明確）、日本語とサービス名の表記、根拠の引用が正答を本当に支えているか。通す候補のIDを "
             f"<code>python -m tools.generate.saa record-review --batch {e(a.batch)} --accept c01,c02 --reviewer &lt;点検したAI&gt;</code>"
             " で記録する。照合に通らなかった候補（赤）は記録できない。</p>"]
    for c in data["candidates"]:
        it, g = c.get("item"), c.get("grounding") or {}
        ok = c["status"] == "grounded"
        parts.append(f"<div class='c {'ok' if ok else 'ng'}'><h2>{e(c['id'])} {'照合OK' if ok else e(c['status'])} "
                     f"— タスク{e(c['slot']['task'])} {e(c['slot']['task_name'])}</h2>")
        if not ok:
            parts.append(f"<p class=meta>理由: {e('; '.join(c.get('reasons', [])))}</p>")
        if not it:
            parts.append("</div>")
            continue
        ans = set(it["answer"])
        parts.append(f"<p class=meta>論点: {e(it.get('topic', ''))} ／ {it['select']}つ選択 ／ 生成: {e((c.get('generated') or {}).get('model', ''))}</p>")
        parts.append(f"<div class=stem>{e(it['stem'])}</div><ol>")
        for ch in it["choices"]:
            parts.append(f"<li class='{'ans' if ch['key'] in ans else ''}'>{e(ch['key'])}. {e(ch['text'])}{' ← 正答' if ch['key'] in ans else ''}</li>")
        parts.append("</ol><table>")
        gch = {x.get("key"): x for x in g.get("choices", [])}
        for r in it["rationale"]:
            gc = gch.get(r["key"], {})
            parts.append(f"<tr><td>{e(r['key'])}</td><td>{e(r['claim'])}<br><span class=meta>{'○' if r['correct'] else '×'} {e(r['reason'])}</span></td>"
                         f"<td class=meta>照合: {'OK' if gc.get('ok') else 'NG'} {e(gc.get('note', ''))}</td></tr>")
        parts.append("</table><p class=meta>根拠: " + " ／ ".join(
            f"<a href='{e(s['url'])}' target=_blank rel=noopener>{e(s.get('note') or s['url'])}</a>" for s in it["sources"]) + "</p>")
        if g:
            parts.append(f"<p class=meta>照合（{e(g.get('model', ''))}）: {e(g.get('verdict') or '')} — {e(g.get('summary', ''))}</p>")
            for ev in g.get("evidence", []):
                parts.append(f"<p class='q {'found' if ev['found'] else 'missing'}'>{'✓ 本文に実在' if ev['found'] else '✗ 本文に無い'}: "
                             f"“{e(ev['quote'])}”</p>")
        parts.append("</div>")
    out = batch_dir(a.batch) / "sheet.html"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text("\n".join(parts), "utf-8")
    print(out)
    return 0


# --- 記録 --------------------------------------------------------------------------------
def to_pool_item(batch: str, c: dict, reviewer: str) -> dict:
    it, g = c["item"], c["grounding"]
    no = int(c["id"][1:])
    item = {"id": f"gen:aws-saa:{batch}:q{no:02d}", "no": no, **it,
            "generated": c["generated"],
            "grounding": {k: g[k] for k in ("model", "prompt_version", "at", "verdict", "summary", "pages")}
                         | {"evidence": [x for x in g["evidence"] if x["found"]]},
            "verified": True}
    # 点検したのは人でなくAI（生成・照合とは別のモデル）。誰が何を確かめたかをそのまま残す
    item["review"] = {"sha256": review_hash(item), "at": now(), "checks": ["grounding", "ai-review"], "reviewer": reviewer}
    return item


def cmd_record(a) -> int:
    data = load(a.batch)
    by_id = {c["id"]: c for c in data["candidates"]}
    accept = [x.strip() for x in a.accept.split(",") if x.strip()]
    bad = [x for x in accept if x not in by_id or by_id[x]["status"] != "grounded"]
    if bad:
        raise SystemExit(f"照合に通った候補だけを記録できます: {', '.join(bad)}")
    gen_models = {(by_id[x].get("generated") or {}).get("model", "").split(" ")[0] for x in accept}
    if not a.reviewer.strip() or a.reviewer.split(" ")[0] in gen_models:
        raise SystemExit("--reviewer には、生成・照合に使ったものとは別のAIを指定してください")
    path = POOL_DIR / f"{a.batch}.json"
    pool = json.loads(path.read_text("utf-8")) if path.exists() else {
        "pool": "aws-saa-gen", "exam": a.batch, "exam_label": f"生成{a.batch[-2:]}", "exam_name": f"SAA-C03 生成問題（{a.batch}）",
        "part": "saa", "part_label": "SAA-C03", "format": "mcqx", "provenance": GENERATED, "taxonomy": TAXONOMY,
        "note": "tools.generate.saa で生成し、根拠ページとの照合と、生成とは別のAIによる点検を経て record-review で記録した問題。",
        "items": []}
    items = {i["id"]: i for i in pool["items"]}
    for cid in accept:
        it = to_pool_item(a.batch, by_id[cid], a.reviewer)
        items[it["id"]] = it
    pool["items"] = sorted(items.values(), key=lambda i: i["no"])
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(pool, ensure_ascii=False, indent=1) + "\n", "utf-8")
    Catalog()  # 書いた結果が教材の検査に通ることを確かめる（通らなければ例外）
    print(f"{path} に {len(accept)} 問を記録（計 {len(pool['items'])} 問）")
    bp = load_blueprint()
    marks = {by_id[cid]["slot"].get("blueprint"): f"gen:aws-saa:{a.batch}:q{int(cid[1:]):02d}" for cid in accept}
    if bp and any(marks):
        for s in bp["slots"]:
            if s["id"] in marks and marks[s["id"]] not in s.setdefault("items", []):
                s["items"].append(marks[s["id"]])
        save_blueprint(bp)
        print(f"{BLUEPRINT.name} の論点 {len([m for m in marks if m])} 個を埋めた")
    return 0


def cmd_blueprint(a) -> int:
    """設計表の埋まり具合（タスクごと）と、同じ論点に2問以上ある箇所。"""
    bp = load_blueprint()
    if not bp:
        raise SystemExit(f"設計表がありません: {BLUEPRINT}")
    by_task: dict[str, list[dict]] = {}
    for s in bp["slots"]:
        by_task.setdefault(s["task"], []).append(s)
    total = done = 0
    for t, ss in by_task.items():
        k = sum(1 for s in ss if s.get("items"))
        total, done = total + len(ss), done + k
        print(f"タスク{t:<4} {k:>3} / {len(ss):>3}")
    print(f"計     {done:>3} / {total:>3}")
    for s in bp["slots"]:
        if len(s.get("items") or []) > 1:
            print(f"重複: {s['id']} {s['topic']} ← {', '.join(s['items'])}")
    return 0


def cmd_reported(a) -> int:
    """学習者が「この問題はおかしい」と通報した生成問題。DBは読み取り専用で開く。"""
    import sqlite3
    cat = Catalog()
    with sqlite3.connect(Path(a.db).resolve().as_uri() + "?mode=ro", uri=True) as conn:
        conn.row_factory = sqlite3.Row
        rows = conn.execute("SELECT course, item_id, reported, reported_at FROM item_state WHERE reported IS NOT NULL "
                            "ORDER BY reported_at").fetchall()
    n = 0
    for r in rows:
        it = cat.items.get(r["item_id"])
        current = (it or {}).get("review", {}).get("sha256")
        if not it or current != r["reported"]:
            continue  # 通報後に作り直された（ハッシュが変わった）ものは対象外
        n += 1
        print(f"{r['reported_at']} {r['item_id']} タスク{it['task']} {it.get('topic', '')}")
    print(f"通報中 {n} 問")
    return 0


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="python -m tools.generate.saa")
    sub = ap.add_subparsers(dest="cmd", required=True)
    g = sub.add_parser("generate")
    g.add_argument("--batch", required=True)
    g.add_argument("--count", type=int, default=10)
    g.add_argument("--multi-ratio", type=float, default=0.25, help="複数選択にする割合")
    g.add_argument("--model")
    g.add_argument("--effort", default="high")
    g.add_argument("--revisions", type=int, default=1, help="照合で落ちた候補を、指摘つきで作り直す回数")
    g.add_argument("--redo", action="store_true", help="作成済みのうち照合に通っていない候補を作り直す")
    for name in ("status", "sheet"):
        sub.add_parser(name).add_argument("--batch", required=True)
    r = sub.add_parser("record-review")
    r.add_argument("--batch", required=True)
    r.add_argument("--accept", required=True, help="点検で通した候補ID（カンマ区切り）")
    r.add_argument("--reviewer", required=True, help="点検したAI（生成・照合とは別のもの。例 claude-opus-5-5）")
    sub.add_parser("reported").add_argument("--db", default=str(ROOT / "var" / "study.db"))
    sub.add_parser("blueprint")
    a = ap.parse_args(argv)
    sys.stdout.reconfigure(encoding="utf-8")
    return {"generate": cmd_generate, "status": cmd_status, "sheet": cmd_sheet, "record-review": cmd_record,
            "reported": cmd_reported, "blueprint": cmd_blueprint}[a.cmd](a)


if __name__ == "__main__":
    raise SystemExit(main())
