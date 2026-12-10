"""AIの解説に添える図解（画像1枚）。Codex で2段階に作る。

① 教えるメモ: 問題と公式の正答から、学習者に何を理解させたいか（仕組み・式・因果・具体例・選択肢ごとの判断）を
   JSON で書かせる。図の種類や配置は決めさせない（決めさせると、画像がその配置の清書になった。2026-10-05）。
   アプリは形と、正答が公式の正答と一致することを確かめる。
② 画像: 目的（理解を深める図示）とメモだけを渡し、表現はすべて画像生成に任せる。

以前の形式（図の種類ごとの JSON。web/js/infographic.js が描く）は、保存済みの表示のためだけに画面側に残す。
"""
from __future__ import annotations

import json
import re

KANA = ("ア", "イ", "ウ", "エ")

_str = {"type": "string"}
SCHEMA = {
    "type": "object",
    "properties": {
        "title": _str,
        "goal": _str,
        "core": {"type": "array", "items": _str, "minItems": 1},
        "example": _str,
        "options": {"type": "array", "items": {"type": "object", "properties": {
            "label": {"type": "string", "enum": list(KANA)}, "claim": _str, "is_answer": {"type": "boolean"}, "reason": _str,
            "describes": _str},
            "required": ["label", "claim", "is_answer", "reason"]}},
        "answer": {"type": "string", "enum": list(KANA)},
        "pitfalls": {"type": "array", "items": _str},
    },
    "required": ["title", "goal", "core", "options", "answer"],
}

_PROMPT_BODY = """この問題を解いた学習者のために、理解を深める図解を作ります。ここでは図の作り方は考えず、
図解で「何を理解させたいか」を整理した教えるメモを書いてください。描き方は別の担当が決めます。

メモの書き方:
- title: 図解の見出し（20字以内）。
- goal: この図解を見終えた学習者が理解していること（1〜2文）。選択肢の正誤を覚えることではなく、
  正誤を自分で判断できるようになるための理解を目標にする。
- core: その理解の中身（3〜6項目）。この問題を解くのに必要な定義・仕組み・計算式・因果関係・判断の基準を、
  似た問題にも使える形で書く。計算式や指標があれば、式と各項の意味、値の読み方（大きい・小さい・1のとき何を意味するか）まで書く。
  略語（MTBF・ROI など）は、略していない語句と日本語の意味を添える（例: MTBF（Mean Time Between Failures：平均故障間隔））。
  重要な略語やキーワードは、元の語の意味・語の成り立ち・命名の由来（語源）を短く説明し、名前と概念のつながりも書く。
  略語は元の語句を構成する重要な語の意味も説明する。語源・由来が不確かなら「要確認」とし、推測や語呂合わせを語源として書かない。
- example: 理解を助ける具体例や数値例（あれば。数値は正しく計算する）。
- options: 選択肢ごとに、label（ア〜エ）、claim（その選択肢が言っていること。言い換えずに要約する）、
  is_answer（この選択肢が正答か）、reason（なぜそう言えるか。誤っている選択肢は、どこが誤りで正しくはどうかを書く）。
  claim と reason を混ぜない（claim には選択肢の主張だけを書く）。
  describes（正答以外の選択肢が、実は別の用語・手法・概念の説明になっていれば、その名前と意味。正答以外の選択肢は
  そうなっていることが多い。何かの説明になっていなければ空にし、確信できなければ「要確認」と書く）。
- answer: 正答の選択肢（ア〜エ）。公式の正答と一致させる。
- pitfalls: 間違えやすい点（あれば）。

内容は問題文と公式の正答に基づける。確信できないことは書かない。

出力は次の JSON Schema に従う JSON オブジェクト1つだけにしてください（前後に文章やコードフェンスを付けない）:
"""
PROMPT = _PROMPT_BODY + json.dumps(SCHEMA, ensure_ascii=False)


_ELEMENTARY_BODY = """通常の図解では理解しきれなかった学習者のために、「図解（小学生向け）」の教えるメモを作ってください。
小学校高学年の子が専門知識なしで理解できることを目指します。学習者を子ども扱いせず、落ち着いた日本語で丁寧に教えてください。
図の種類や配置は決めず、何をどの順に理解してほしいかを書きます。通常の図解や過去の説明を見ていなくても理解できる内容にしてください。

- title: 身近な言葉の見出し（20字以内）。
- goal: この図解を見たあと、何がなぜそうなるかを自分の言葉で説明できるようになるか（1〜2文）。
- core: 理解の中身を3〜6項目。前提となる意味から始め、一つずつ理由をつなぎ、最後に問題の考え方へ戻す。
  短い文で、一文に一つの考えを書く。「当然」「つまり」だけで説明を飛ばさない。
  専門用語はまず日常の言葉で意味を説明してから正式名称を添える。略語には略していない語句と日本語の意味を添える。
  重要な略語やキーワードは、元の語の意味・語の成り立ち・命名の由来（語源）をやさしい言葉で説明し、名前と概念を結び付ける。
  略語は元の語句を構成する重要な語の意味も説明する。由来が不確かなら「要確認」とし、推測や語呂合わせを語源として書かない。
  計算は、何を数えるか、なぜ足す・割るのか、単位、途中の計算、結果が何を意味するかまで省略しない。
  割合・指数なども既に知っていると決めつけず、この問題で必要な意味を説明する。
- example: 買い物・おこづかい・学校などの身近な具体例を一つ。仮の例と問題の条件を明確に分ける。
  数値例は小さく計算しやすい数を使い、正しく計算する。例の何が問題の何に対応するかを示す。
  例えが実際の仕組みと違うところは説明し、例えだけで誤った理解に誘導しない。
- options: 各選択肢の label（ア〜エ）、claim（その選択肢の主張だけ）、is_answer（正答か）、reason（理由をやさしい言葉で）。
  誤った主張と正しい事実を混ぜない。describes は別の概念の説明ならその名前とやさしい意味、なければ空、確信がなければ「要確認」。
- answer: 公式の正答と一致する選択肢（ア〜エ）。
- pitfalls: つまずきやすい点と、どう考えると理解できるか。

やさしくしても事実・条件・因果関係は変えない。問題文と公式の正答に基づけ、確信できないことは書かない。
出力は次の JSON Schema に従う JSON オブジェクト1つだけ（前後の文章・コードフェンスなし）:
"""
ELEMENTARY_PROMPT = _ELEMENTARY_BODY + json.dumps(SCHEMA, ensure_ascii=False)

# 生成問題（mcqx: AWS など。選択肢 A〜F、複数選択あり）。正答は公式ではなく「根拠と照合・確認済みのAI生成の正答」。
# 四択の文面のうち、選択肢の記号・正答の形・正答の出どころだけを置き換える。
X_SCHEMA = json.loads(json.dumps(SCHEMA))
X_SCHEMA["properties"]["options"]["items"]["properties"]["label"] = {"type": "string"}
X_SCHEMA["properties"]["answer"] = {"type": "array", "items": {"type": "string"}, "minItems": 1}


def _x(body: str) -> str:
    for old, new in (("label（ア〜エ）", "label（選択肢の記号。A・B…）"),
                     ("answer: 正答の選択肢（ア〜エ）。公式の正答と一致させる。",
                      "answer: 正答の選択肢の記号の配列（複数選択なら正答をすべて。例 [\"A\", \"C\"]）。示された正答と一致させる。"),
                     ("answer: 公式の正答と一致する選択肢（ア〜エ）。",
                      "answer: 示された正答と一致する選択肢の記号の配列（複数選択なら正答をすべて）。"),
                     ("問題文と公式の正答", "問題文と示された正答・根拠のAWS公式ドキュメント"),
                     ("公式の正答", "示された正答")):
        body = body.replace(old, new)
    assert "ア〜エ" not in body and "公式の正答" not in body, "四択の文面が変わったら置換を見直す"
    return body


X_PROMPT = _x(_PROMPT_BODY) + json.dumps(X_SCHEMA, ensure_ascii=False)
X_ELEMENTARY_PROMPT = _x(_ELEMENTARY_BODY) + json.dumps(X_SCHEMA, ensure_ascii=False)


# 記述式（午後・科目B）の図解。選択肢の代わりに、設問ごとに「何が問われ、公式の解答例の要点は何で、
# 問題文のどこを根拠にするか」を書かせる。正答の照合は、公式の解答例を文脈に渡して内容で守る（設問の形は表記を確かめる）。
WRITTEN_SCHEMA = {
    "type": "object",
    "properties": {
        "title": _str,
        "goal": _str,
        "core": {"type": "array", "items": _str, "minItems": 1},
        "example": _str,
        "setsumon": {"type": "array", "minItems": 1, "items": {"type": "object", "properties": {
            "label": _str, "asks": _str, "point": _str, "basis": _str},
            "required": ["label", "asks", "point"]}},
        "pitfalls": {"type": "array", "items": _str},
    },
    "required": ["title", "goal", "core", "setsumon"],
}

_WRITTEN_FIELDS = """- setsumon: 設問ごとに（3〜8項目。小問が多いときは関連する小問をまとめてよい）、label（例「設問1」「設問2(1)」）、
  asks（何が問われているか）、point（公式の解答例・解答の要点が押さえていること。解答例を丸写しせず、なぜそれが答えになるかが
  分かるように要約する）、basis（問題文のどの記述・どの知識が根拠になるか。本文の該当箇所を短く示す）。
  公式の解答例と食い違うことは書かない。解答例が読み取れない設問は point を「原本の解答例を参照」とする。
- pitfalls: 答案で落としやすい点（問われたことからずれる・条件の拾い漏れ・用語の取り違えなど。あれば）。

内容は問題文と公式の出題趣旨・解答例・採点講評に基づける。確信できないことは書かない。"""

WRITTEN_PROMPT = """この記述式の問題（事例を読んで設問に答える）を解いた学習者のために、理解を深める図解を作ります。
ここでは図の作り方は考えず、図解で「何を理解させたいか」を整理した教えるメモを書いてください。描き方は別の担当が決めます。

メモの書き方:
- title: 図解の見出し（20字以内）。
- goal: この図解を見終えた学習者が理解していること（1〜2文）。解答例を覚えることではなく、事例のどこに着目すれば
  同じ種類の設問に自分で答えられるかを目標にする。
- core: この問題を解くのに必要な理解（3〜6項目）。事例の状況（登場する組織・システム・攻撃や障害の流れ）の要点と、
  設問を解くのに必要な技術の仕組み・用語・判断の基準を、似た問題にも使える形で書く。
  略語（TLS・WAF など）は、略していない語句と日本語の意味を添える。重要な略語やキーワードは、元の語の意味・語の成り立ち・
  命名の由来（語源）を短く説明する。語源・由来が不確かなら「要確認」とし、推測や語呂合わせを語源として書かない。
- example: 理解を助ける具体例（あれば。事例の構成やデータの流れを短く追うなど）。
""" + _WRITTEN_FIELDS + """

出力は次の JSON Schema に従う JSON オブジェクト1つだけにしてください（前後に文章やコードフェンスを付けない）:
""" + json.dumps(WRITTEN_SCHEMA, ensure_ascii=False)

WRITTEN_ELEMENTARY_PROMPT = """通常の図解では理解しきれなかった学習者のために、この記述式の問題（事例を読んで設問に答える）の
「図解（小学生向け）」の教えるメモを作ってください。小学校高学年の子が専門知識なしで理解できることを目指します。
学習者を子ども扱いせず、落ち着いた日本語で丁寧に教えてください。図の種類や配置は決めず、何をどの順に理解してほしいかを書きます。

- title: 身近な言葉の見出し（20字以内）。
- goal: この図解を見たあと、事例で何が起きていて、設問の答えがなぜそうなるかを自分の言葉で説明できるようになるか（1〜2文）。
- core: 理解の中身を3〜6項目。事例の登場人物・仕組みを日常の言葉で説明してから、一つずつ理由をつなぐ。
  専門用語はまず日常の言葉で意味を説明してから正式名称を添える。略語には略していない語句と日本語の意味を添える。
  重要な略語やキーワードは語源や命名の由来をやさしく説明し、由来が不確かなら「要確認」とする。
- example: 身近な具体例を一つ。例の何が事例の何に対応するかを示し、例えが実際の仕組みと違うところは説明する。
""" + _WRITTEN_FIELDS + """
やさしくしても事実・条件・因果関係は変えない。
出力は次の JSON Schema に従う JSON オブジェクト1つだけ（前後の文章・コードフェンスなし）:
""" + json.dumps(WRITTEN_SCHEMA, ensure_ascii=False)


def _clean(s, n: int = 300) -> str:
    return re.sub(r"\s+", " ", str(s or "")).strip()[:n]


def normalize(text: str, official_answer: str | None = None) -> dict:
    """AIの返したメモを検証して整える。形が足りない・正答が公式と食い違うときは ValueError（画面にエラーとして出す）。"""
    m = re.search(r"\{.*\}", text or "", re.S)
    try:
        raw = json.loads(m.group(0)) if m else None
    except json.JSONDecodeError:
        raw = None
    if not isinstance(raw, dict):
        raise ValueError("図解のメモを読み取れませんでした")
    memo = {"title": _clean(raw.get("title"), 40), "goal": _clean(raw.get("goal")),
            "core": [_clean(c) for c in raw.get("core") or [] if _clean(c)][:6],
            "example": _clean(raw.get("example"), 400),
            "options": [], "answer": _clean(raw.get("answer"), 2),
            "pitfalls": [_clean(p) for p in raw.get("pitfalls") or [] if _clean(p)][:4]}
    for o in raw.get("options") or []:
        if isinstance(o, dict) and o.get("label") in KANA and _clean(o.get("claim")):
            memo["options"].append({"label": o["label"], "claim": _clean(o.get("claim")),
                                    "is_answer": o.get("is_answer") is True, "reason": _clean(o.get("reason")),
                                    "describes": _clean(o.get("describes"))})
    memo["options"].sort(key=lambda o: KANA.index(o["label"]))
    if not memo["title"] or not memo["goal"] or not memo["core"]:
        raise ValueError("図解のメモに見出し・目標・理解の中身が足りません")
    if memo["answer"] not in KANA:
        raise ValueError("図解のメモに正答がありません")
    if official_answer and memo["answer"] != official_answer:
        raise ValueError(f"図解のメモの正答（{memo['answer']}）が公式の正答（{official_answer}）と食い違うため使いません")
    marked = [o["label"] for o in memo["options"] if o["is_answer"]]
    if memo["options"] and marked != [memo["answer"]]:
        raise ValueError("図解のメモで、正答とした選択肢と各選択肢の判断が食い違うため使いません")
    return memo


def normalize_x(text: str, answer: str | list[str], labels: list[str]) -> dict:
    """生成問題（mcqx）の教えるメモを検証して整える。正答は記号の集合で照らす（複数選択は全部一致）。
    memo["answer"] は表示用に「A、C」の形の文字列で持つ（四択のメモと同じ形で画面・画像の依頼に使う）。"""
    m = re.search(r"\{.*\}", text or "", re.S)
    try:
        raw = json.loads(m.group(0)) if m else None
    except json.JSONDecodeError:
        raw = None
    if not isinstance(raw, dict):
        raise ValueError("図解のメモを読み取れませんでした")
    if isinstance(answer, str):  # カタログでは "A,C" の形
        answer = [a for a in answer.split(",") if a]
    got = raw.get("answer")
    got = [str(a).strip() for a in (got if isinstance(got, list) else re.split(r"[,、\s]+", str(got or ""))) if str(a).strip()]
    memo = {"title": _clean(raw.get("title"), 40), "goal": _clean(raw.get("goal")),
            "core": [_clean(c) for c in raw.get("core") or [] if _clean(c)][:6],
            "example": _clean(raw.get("example"), 400),
            "options": [], "answer": "、".join(sorted(set(got))),
            "pitfalls": [_clean(p) for p in raw.get("pitfalls") or [] if _clean(p)][:4]}
    for o in raw.get("options") or []:
        if isinstance(o, dict) and o.get("label") in labels and _clean(o.get("claim")):
            memo["options"].append({"label": o["label"], "claim": _clean(o.get("claim")),
                                    "is_answer": o.get("is_answer") is True, "reason": _clean(o.get("reason")),
                                    "describes": _clean(o.get("describes"))})
    memo["options"].sort(key=lambda o: labels.index(o["label"]))
    if not memo["title"] or not memo["goal"] or not memo["core"]:
        raise ValueError("図解のメモに見出し・目標・理解の中身が足りません")
    if not got or not set(got) <= set(labels):
        raise ValueError("図解のメモに正答がありません")
    if set(got) != set(answer):
        raise ValueError(f"図解のメモの正答（{memo['answer']}）が問題の正答（{'、'.join(answer)}）と食い違うため使いません")
    marked = {o["label"] for o in memo["options"] if o["is_answer"]}
    if memo["options"] and marked != set(answer):
        raise ValueError("図解のメモで、正答とした選択肢と各選択肢の判断が食い違うため使いません")
    return memo


def normalize_written(text: str) -> dict:
    """記述式の教えるメモを検証して整える。形が足りないときは ValueError（画面にエラーとして出す）。"""
    m = re.search(r"\{.*\}", text or "", re.S)
    try:
        raw = json.loads(m.group(0)) if m else None
    except json.JSONDecodeError:
        raw = None
    if not isinstance(raw, dict):
        raise ValueError("図解のメモを読み取れませんでした")
    memo = {"title": _clean(raw.get("title"), 40), "goal": _clean(raw.get("goal")),
            "core": [_clean(c) for c in raw.get("core") or [] if _clean(c)][:6],
            "example": _clean(raw.get("example"), 400), "setsumon": [],
            "pitfalls": [_clean(p) for p in raw.get("pitfalls") or [] if _clean(p)][:4]}
    for q in raw.get("setsumon") or []:
        if isinstance(q, dict) and _clean(q.get("label"), 20) and _clean(q.get("point")):
            memo["setsumon"].append({"label": _clean(q.get("label"), 20), "asks": _clean(q.get("asks")),
                                     "point": _clean(q.get("point")), "basis": _clean(q.get("basis"))})
    memo["setsumon"] = memo["setsumon"][:8]
    if not memo["title"] or not memo["goal"] or not memo["core"]:
        raise ValueError("図解のメモに見出し・目標・理解の中身が足りません")
    if not memo["setsumon"]:
        raise ValueError("図解のメモに設問ごとの要点がありません")
    return memo


# 画像生成への依頼。伝えるのは目的（理解を深める図示）とメモと正確さだけで、表現は任せる。
# 描き方を指示するほど、画像はその指示の清書に近づいた（2026-10-05。経緯は CONTEXT.md）。
IMAGE_BRIEF = """資格試験の問題を解いた学習者のために、理解を深めるための図解を1枚、画像で作ってください。

目的は、答えや選択肢の正誤を並べることではなく、学習者が「なぜそうなるのか」を腑に落として、
似た問題でも自分で判断できる理解として記憶に残すことです。下の「理解してほしいこと」が図解の中心です。
仕組み・計算式・因果・違いが目で見て分かるように図示してください。

どう表現するか（構図、図の形、比喩やイラスト、文字の量と言い回し、配色、画風）は、理解が深まるようにすべて自由に決めてください。

正確さだけは守ってください:
- 下のメモは、問題と正答から作った内容です。事実・用語・式・数値はメモと食い違わないようにする（用語・式・数値はメモの表記のまま）。
- 選択肢を描くなら、選択肢の主張と、正しい事実（なぜ誤りか）を取り違えない。誤っている選択肢の主張を、正しい事実のように見せない。
  正答以外の選択肢が「実は」別の用語の説明になっているときは、それも理解の材料になる（用語どうしの違いが分かる）。
- 略語を描くときは、略していない語句と意味も分かるようにする（メモにある語句をそのまま使う）。
- メモにある重要な略語・キーワードの語源や命名の由来も図解に含め、元の語の意味と概念のつながりが分かるようにする。
  メモにない由来を補わず、「要確認」は不確かな説明として保つ。語呂合わせを実際の語源として描かない。
- 文字は日本語で、誤字のないように。学習者はスマホでも見ます。
"""


ELEMENTARY_IMAGE_BRIEF = """通常の図解では理解しきれなかった学習者のために、「図解（小学生向け）」のインフォグラフィックを1枚、画像で作ってください。
小学校高学年の子が専門知識なしで読んでも、仕組みと「なぜそうなるか」を理解できることが目的です。
通常の図解を見ていなくても分かるように、下のメモの前提・身近な具体例・理由のつながりを丁寧に図示してください。
かわいい絵にするだけでなく、説明の飛躍を埋め、似た問題でも自分で考えられる理解につなげてください。

身近な言葉と短い文を使い、専門用語はやさしい意味と正式名称の対応が分かるようにしてください。
計算があれば、数と単位の意味、なぜその計算をするか、途中の計算、結果の読み方が分かるようにしてください。
例えは何が実際の仕組みに対応するかを示し、仮の例と問題の条件を区別してください。学習者を子ども扱いする口調は避けてください。
構図、図の形、比喩やイラスト、文字の量、配色、画風は、理解が深まるように自由に決めてください。

正確さは守ってください:
- 事実・条件・因果・用語・式・数値はメモと食い違わないようにする。用語・式・数値はメモの表記を保つ。
- 選択肢を描くなら、その主張と正しい事実（なぜ誤りか）を取り違えない。
- 略語を描くときは、略していない語句と日本語の意味も分かるようにする。
- メモにある重要な略語・キーワードの語源や命名の由来も、やさしい言葉で図解に含め、名前と概念のつながりを伝える。
  メモにない由来を補わず、「要確認」は不確かな説明として保つ。語呂合わせを実際の語源として描かない。
- 文字は日本語で誤字なく、スマホでも説明を読めるようにする。
"""


def normalize_for(item: dict, text: str) -> dict:
    """問題の形式に合わせてメモを検証する（四択・複数選択は公式／示された正答と突き合わせる）。"""
    if item.get("format") == "written":
        return normalize_written(text)
    if item.get("format") == "mcqx":
        return normalize_x(text, item["answer"], [c["key"] for c in item["choices"]])
    return normalize(text, item.get("answer"))


def to_image_prompt(memo: dict, *, elementary: bool = False) -> str:
    """教えるメモから画像生成への依頼を作る。"""
    lines = [ELEMENTARY_IMAGE_BRIEF if elementary else IMAGE_BRIEF, "メモ:", f"- 見出し: {memo['title']}", f"- この図解のゴール: {memo['goal']}", "- 理解してほしいこと:"]
    lines += [f"  - {c}" for c in memo["core"]]
    if memo.get("example"):
        lines.append(f"- 具体例: {memo['example']}")
    if memo.get("options"):
        lines.append("- 選択肢の検討（正答は " + memo["answer"] + "）:")
        lines += [f"  - {o['label']}（{'正答' if o['is_answer'] else '正答ではない'}）主張: {o['claim']} ／ 理由: {o['reason']}"
                  + (f" ／ 実は: {o['describes']}" if o.get("describes") else "") for o in memo["options"]]
    if memo.get("setsumon"):
        lines.insert(1, "この問題は記述式（事例を読んで設問に答える）。設問ごとの公式解答例の要点と、問題文の根拠を取り違えない。"
                        "事例の会社名・システム名・用語はメモの表記のまま使う。\n")
        lines.append("- 設問ごとの考え方（要点は公式の解答例に基づく）:")
        lines += [f"  - {q['label']} 問われていること: {q['asks']} ／ 要点: {q['point']}"
                  + (f" ／ 根拠: {q['basis']}" if q.get("basis") else "") for q in memo["setsumon"]]
    if memo.get("pitfalls"):
        lines.append("- 間違えやすい点:")
        lines += [f"  - {p}" for p in memo["pitfalls"]]
    return "\n".join(lines) + "\n"
