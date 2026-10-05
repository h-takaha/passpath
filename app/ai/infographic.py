"""AIの解説に添えるインフォグラフィック（図を複数組み合わせた1枚）。

AIには「図の種類と中身」を JSON で書かせ、描画は画面側（web/js/infographic.js）が型ごとに行う。
描画のための記法（mermaid 等）を AI に書かせないので、記法の崩れで図が出ないことがない。
ローカルLLMでは JSON Schema を Ollama の構造化出力に渡し、形の正しい JSON だけが返るようにする。
"""
from __future__ import annotations

import json
import re

PANEL_TYPES = {
    "flow": "フロー図（手順・判断の流れ。分岐があれば nodes/edges）",
    "process": "プロセス図（工程・フェーズ。入力→処理→出力など）",
    "relation": "関係図（要素どうしの関係。nodes/edges）",
    "comparison": "比較図（選択肢や用語を観点ごとに比べる表）",
    "matrix": "マトリクス図（2つの軸で4象限に分類。PPMなど）",
    "hierarchy": "階層図（上位・下位の関係。組織や分類の上下）",
    "tree": "ツリー図（分岐していく分類・決定木）",
    "timeline": "タイムライン（時系列・年表・期間）",
    "cycle": "循環図（繰り返すサイクル。PDCAなど）",
    "venn": "ベン図（2〜3個の集合の共通点と相違点）",
    "pyramid": "ピラミッド図（下ほど土台・上ほど少数や高次）",
    "concept": "概念図（中心の概念と、それを構成する要素）",
    "structure": "構造図（層・構成要素の積み重ね。アーキテクチャなど）",
    "layout": "地図・配置図（場所や構成要素の配置）",
    "chart": "グラフ（数値の比較・推移・割合。棒・折れ線・円）",
}

_str = {"type": "string"}
_strs = {"type": "array", "items": _str}

PANEL_SCHEMA = {
    "type": "object",
    "properties": {
        "type": {"type": "string", "enum": list(PANEL_TYPES)},
        "title": _str,
        "caption": _str,
        "steps": {"type": "array", "items": {"type": "object", "properties": {"label": _str, "detail": _str},
                                              "required": ["label"]}},
        "nodes": {"type": "array", "items": {"type": "object", "properties": {"id": _str, "label": _str, "parent": _str},
                                              "required": ["id", "label"]}},
        "edges": {"type": "array", "items": {"type": "object", "properties": {"from": _str, "to": _str, "label": _str},
                                              "required": ["from", "to"]}},
        "columns": _strs,
        "rows": {"type": "array", "items": {"type": "object", "properties": {"label": _str, "values": _strs},
                                             "required": ["label", "values"]}},
        "x_axis": {"type": "object", "properties": {"label": _str, "low": _str, "high": _str}},
        "y_axis": {"type": "object", "properties": {"label": _str, "low": _str, "high": _str}},
        "quadrants": {"type": "array", "items": {"type": "object", "properties": {
            "position": {"type": "string", "enum": ["top_left", "top_right", "bottom_left", "bottom_right"]},
            "label": _str, "items": _strs}, "required": ["position", "label"]}},
        "events": {"type": "array", "items": {"type": "object", "properties": {"when": _str, "label": _str, "detail": _str},
                                               "required": ["when", "label"]}},
        "sets": {"type": "array", "items": {"type": "object", "properties": {"label": _str, "items": _strs},
                                             "required": ["label"]}},
        "overlap": _strs,
        "levels": {"type": "array", "items": {"type": "object", "properties": {"label": _str, "detail": _str},
                                               "required": ["label"]}},
        "layers": {"type": "array", "items": {"type": "object", "properties": {"label": _str, "items": _strs},
                                               "required": ["label"]}},
        "grid": {"type": "array", "items": _strs},
        "chart": {"type": "object", "properties": {
            "kind": {"type": "string", "enum": ["bar", "line", "pie"]},
            "labels": _strs, "unit": _str,
            "series": {"type": "array", "items": {"type": "object", "properties": {
                "name": _str, "values": {"type": "array", "items": {"type": "number"}}}, "required": ["name", "values"]}}}},
    },
    "required": ["type", "title", "caption"],
}

SCHEMA = {
    "type": "object",
    "properties": {
        "title": _str,
        "summary": _str,
        "panels": {"type": "array", "items": PANEL_SCHEMA, "minItems": 1, "maxItems": 4},
    },
    "required": ["title", "summary", "panels"],
}

PROMPT = """この問題の理解を助けるインフォグラフィックを作ってください。文章の解説とは別に、図だけで要点がつかめるようにします。

図の選び方:
- この問題の内容を説明するのに最も適した図の種類を、下の一覧から選んで組み合わせる。図の数は内容に応じて2〜4個（単純な知識問題なら2個、計算や複数の概念が絡む問題なら3〜4個）。
- 同じ種類の図を重ねない。フロー図ばかりにしない。内容が「比較」なら比較図やベン図、「分類」ならマトリクス図やツリー図、
  「順序」ならフロー図やタイムライン、「繰り返し」なら循環図、「構成」なら構造図や概念図、「数値」ならグラフ、を優先する。
- 図の種類:
{types}

各図の書き方:
- title は図の見出し（15字以内）、caption はその図から何を読み取ればよいかを1文で。
- 使う項目は図の種類ごとに決まっている。flow/process は steps（分岐する flow は nodes と edges）、relation/concept は nodes と edges
  （concept は中心の概念を最初の node にする）、hierarchy/tree は nodes の parent で親子をつなぐ（根は parent なし）、
  comparison は columns（比べる対象）と rows（観点ごとの values。columns と同じ数）、matrix は x_axis・y_axis と quadrants、
  timeline は events、cycle は steps（最後の次は最初に戻る）、venn は sets（2〜3個）と overlap（共通する要素）、
  pyramid は levels（上から順に）、structure は layers（上の層から順に）、layout は grid（行ごとの配置）、chart は chart。
- ラベルは日本語で短く（1項目20字以内）。1つの図の要素は3〜8個。
- 数値は問題文に書かれているもの、または正しく計算したものだけを使う。数値を作らない。数値が無ければ chart は使わない。
- 公式の正答と矛盾する内容を描かない。
- summary は全体のまとめを1文で。
"""


def prompt() -> str:
    return PROMPT.format(types="\n".join(f"  - {k}: {v}" for k, v in PANEL_TYPES.items()))


def _clean(s, n: int = 60) -> str:
    return re.sub(r"\s+", " ", str(s or "")).strip()[:n]


def _panel_ok(p: dict) -> bool:
    t = p.get("type")
    if t in ("flow", "process", "cycle"):
        return len(p.get("steps") or []) >= 2 or (t == "flow" and len(p.get("nodes") or []) >= 2)
    if t in ("relation", "concept"):
        return len(p.get("nodes") or []) >= 2
    if t in ("hierarchy", "tree"):
        return len(p.get("nodes") or []) >= 2
    if t == "comparison":
        return len(p.get("columns") or []) >= 2 and len(p.get("rows") or []) >= 1
    if t == "matrix":
        return len(p.get("quadrants") or []) >= 2
    if t == "timeline":
        return len(p.get("events") or []) >= 2
    if t == "venn":
        return 2 <= len(p.get("sets") or []) <= 3
    if t == "pyramid":
        return len(p.get("levels") or []) >= 2
    if t == "structure":
        return len(p.get("layers") or []) >= 2
    if t == "layout":
        return len(p.get("grid") or []) >= 1
    if t == "chart":
        c = p.get("chart") or {}
        return bool(c.get("labels")) and any(len(s.get("values") or []) == len(c["labels"]) for s in c.get("series") or [])
    return False


def normalize(text: str) -> dict:
    """AIの出力（JSON。前後に文章やコードフェンスが付くこともある）を検証し、表示できる図だけを残す。

    描けない図（項目不足・未知の種類）は落とす。1つも残らなければ ValueError。
    """
    m = re.search(r"\{.*\}", text, re.S)
    if not m:
        raise ValueError("インフォグラフィックのJSONがありません")
    data = json.loads(m.group(0))
    panels = []
    seen = set()
    for p in data.get("panels") or []:
        if not isinstance(p, dict) or p.get("type") not in PANEL_TYPES or p["type"] in seen:
            continue
        p["title"] = _clean(p.get("title"), 30)
        p["caption"] = _clean(p.get("caption"), 120)
        if p["type"] == "comparison":
            n = len(p.get("columns") or [])
            p["rows"] = [r for r in p.get("rows") or [] if len(r.get("values") or []) == n]
        if p["type"] == "chart":
            c = p.get("chart") or {}
            c["series"] = [s for s in c.get("series") or [] if len(s.get("values") or []) == len(c.get("labels") or [])]
            p["chart"] = c
        if _panel_ok(p):
            panels.append(p)
            seen.add(p["type"])
    if not panels:
        raise ValueError("表示できる図がありません")
    return {"title": _clean(data.get("title"), 40), "summary": _clean(data.get("summary"), 160), "panels": panels[:4]}
