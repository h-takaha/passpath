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


# ---- 画像生成用のプロンプト ------------------------------------------------------------------
# 検証済みの図解データ（normalize の結果）から、画像生成AIへの指示を組み立てる。
# 文字と数値は「」で囲んでそのまま書かせる（2026-10-05 の試行で、この形の指示なら Codex の画像生成は誤り0だった）。

# 画像生成への指示は「デザインの依頼書」にする。①で検証した中身は「伝える材料」として渡し、
# 構図・図の形・絵や比喩・配色は画像生成に任せる（中身をそのまま図にさせると、表を清書しただけの画像になる。2026-10-05）。
# 正確さのために縛るのは文字だけ: 画像に書く語句と数値は材料にあるものに限り、書くなら一字一句そのまま。
IMAGE_BRIEF = """あなたは、資格試験の受験者向けに学習用インフォグラフィックを作るアートディレクターです。
次の「伝える材料」を読み、この問題の核心が1枚でひと目で分かるビジュアルをデザインしてください。

考え方:
1. まず「いちばん伝えたいこと」を、1つのメインビジュアルで表す方法を考える。
   比喩・場面・図解のどれでもよい（例: 時間とともに目減りするお金、計器盤、天秤、道のり、積み上がるブロック、地図）。
   画面の主役はこのメインビジュアルにし、細かい数値や用語はその中や周りに配置する。
2. 材料は箇条書きのメモにすぎない。材料ごとに枠を作って上から並べる構成にはしない。
   同じ語句・数値を何度も書かない（1つの語句・数値は画像の中で1回まで）。重なる内容はまとめる。
3. 構図・図の種類・アイコン・イラスト・矢印・色分け・画風・配色は自由に決めてよい。表は、比べる数値が多くて他の形では伝わらないときだけ使う。

守ること（正確さのため）:
- 画像に書く文字と数字は、材料に「」で示した語句・数値だけを使い、書くときは一字一句そのまま書く（「」記号は描かない）。
- 文字は必要最小限にする。材料の語句をすべて書く必要はない。長い文は書かず、短い語句にする。
- 材料に無い事実・数値・用語・選択肢記号を新しく書き足さない（絵で表すのはよい）。
- 正答と、その根拠になる数値・用語は必ず入れる。
- 日本語で書く。縦長（2:3 前後）、スマホの画面で読める文字の大きさにする。
"""


def _q(s) -> str:
    return f"「{_clean(s, 160)}」"


def _material(p: dict) -> str:
    """1つの図の中身を「伝える材料」のメモとして書く。図の種類や描き方は伝えず、内容の関係だけを伝える
    （図の種類を添えると、図ごとに枠を作って並べるだけの構成になった。2026-10-05）。"""
    t = p["type"]
    if t in ("flow", "process"):
        if p.get("edges") and p.get("nodes"):
            labels = {str(n.get("id")): n.get("label") for n in p["nodes"]}
            body = "流れ（分岐あり）: " + "、".join(
                f"{_q(labels.get(str(e.get('from')), ''))}から{_q(labels.get(str(e.get('to')), ''))}へ"
                + (f"（{_q(e['label'])}のとき）" if e.get("label") else "") for e in p["edges"])
        else:
            body = "順番: " + " → ".join(_q(st.get("label", "")) + (f"（{_q(st['detail'])}）" if st.get("detail") else "")
                                          for st in p.get("steps") or [])
    elif t in ("relation", "concept"):
        nodes = p.get("nodes") or []
        labels = {str(n.get("id")): n.get("label") for n in nodes}
        body = (f"中心: {_q(nodes[0].get('label'))}。" if t == "concept" and nodes else "") + \
            "要素: " + "、".join(_q(n.get("label")) for n in nodes) + "。"
        links = "、".join(f"{_q(labels.get(str(e.get('from')), ''))}と{_q(labels.get(str(e.get('to')), ''))}"
                          + (f"は{_q(e['label'])}" if e.get("label") else "がつながる") for e in p.get("edges") or [])
        body += f"関係: {links}。" if links else ""
    elif t in ("hierarchy", "tree"):
        nodes = p.get("nodes") or []
        labels = {str(n.get("id")): n.get("label") for n in nodes}
        root = next((n.get("label") for n in nodes if str(n.get("parent") or "") not in labels), "")
        body = f"いちばん上: {_q(root)}。" + "、".join(f"{_q(labels.get(str(n.get('parent'))))}の下に{_q(n.get('label'))}"
                                                  for n in nodes if str(n.get("parent") or "") in labels) + "。"
    elif t == "comparison":
        cols = p.get("columns") or []
        rows = []
        for r in p.get("rows") or []:
            vals = r.get("values") or []
            # 先頭の列見出しは行見出しの列のことが多いので、値と列を後ろからそろえる
            heads = cols[len(cols) - len(vals):] if len(cols) >= len(vals) else [""] * len(vals)
            rows.append(f"{_q(r.get('label'))}: " + "、".join(f"{_q(h)}は{_q(v)}" if h else _q(v) for h, v in zip(heads, vals)))
        body = "比べる内容: " + "。".join(rows) + "。"
    elif t == "matrix":
        x, y = p.get("x_axis") or {}, p.get("y_axis") or {}
        pos = {"top_left": ("低", "高"), "top_right": ("高", "高"), "bottom_left": ("低", "低"), "bottom_right": ("高", "低")}
        quads = []
        for q in p.get("quadrants") or []:
            xs, ys = pos.get(q.get("position"), ("", ""))
            xl = x.get("high") if xs == "高" else x.get("low")
            yl = y.get("high") if ys == "高" else y.get("low")
            quads.append(f"{_q(x.get('label'))}が{_q(xl or xs)}・{_q(y.get('label'))}が{_q(yl or ys)}なら{_q(q.get('label'))}"
                         + ("（" + "、".join(_q(i) for i in q.get("items") or []) + "）" if q.get("items") else ""))
        body = f"2つの軸 {_q(x.get('label'))} と {_q(y.get('label'))} で4つに分ける: " + "。".join(quads) + "。"
    elif t == "timeline":
        body = "時間の順: " + " → ".join(f"{_q(e.get('when'))}に{_q(e.get('label'))}" for e in p.get("events") or [])
    elif t == "cycle":
        body = "繰り返す: " + " → ".join(_q(st.get("label")) for st in p.get("steps") or []) + " →（最初に戻る）"
    elif t == "venn":
        sets = p.get("sets") or []
        body = "。".join(f"{_q(st.get('label'))}だけ: " + "、".join(_q(i) for i in st.get("items") or []) for st in sets) + \
            "。共通: " + "、".join(_q(i) for i in p.get("overlap") or []) + "。"
    elif t == "pyramid":
        body = "上ほど高次・少数、下ほど土台: 上から " + "、".join(_q(l.get("label")) for l in p.get("levels") or [])
    elif t == "structure":
        body = "上から積み重なる層: " + "。".join(
            _q(l.get("label")) + ("（" + "、".join(_q(i) for i in l.get("items") or []) + "）" if l.get("items") else "")
            for l in p.get("layers") or [])
    elif t == "layout":
        body = "配置（行ごと）: " + "。".join(f"{i + 1}行目 " + "、".join(_q(c) if c else "（空き）" for c in r)
                                       for i, r in enumerate(p.get("grid") or []))
    elif t == "chart":
        c = p.get("chart") or {}
        labels = c.get("labels") or []
        body = f"数値（単位{_q(c.get('unit') or 'なし')}）: " + "。".join(
            f"{_q(se.get('name'))} " + "、".join(f"{_q(l)}={_q(v)}" for l, v in zip(labels, se.get("values") or []))
            for se in c.get("series") or []) + "。数値を絵で表すときは大小関係を正しく"
    else:
        body = ""
    point = f"（要点: {_q(p['caption'])}）" if p.get("caption") else ""
    return f"{_q(p['title'])}: {body}{point}"


def to_image_prompt(spec: dict) -> str:
    """①で検証した中身から、画像生成への依頼書を作る（中身はメモとして渡し、描き方は任せる）。"""
    materials = "\n".join(f"- {_material(p)}" for p in spec["panels"])
    return (f"{IMAGE_BRIEF}\n伝える材料:\n"
            f"- 全体の見出し: {_q(spec['title'])}\n- いちばん伝えたいこと: {_q(spec['summary'])}\n"
            f"- メモ:\n{materials}\n")
