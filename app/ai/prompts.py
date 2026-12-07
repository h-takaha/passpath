"""AI家庭教師のプロンプトと文脈。公式情報（IPA公開資料）とAIの説明を混ぜないための規則をここに集める。"""
from __future__ import annotations

import json

from ..content.catalog import Catalog, Course
from ..content.render import render_png
from ..db import Database
from ..engine.study import CAUSES
from . import infographic

SYSTEM = """あなたは資格試験の学習者に付く家庭教師です。次の規則を必ず守ってください。
1. 公式情報（試験実施機関が公開した問題・正答・解答例・出題趣旨・採点講評）を最優先する。公式の正答・解答例と矛盾することは言わない。
2. 公式情報に無い説明はあなた自身の解説である。確信できない点、法令・規格の版や年号などの細部は断定せず「不確実」「要確認」と明記する。
3. 問題文のテキストは原本画像からの機械読取り（OCR）で、誤字・表の崩れを含む。画像が添付されていれば画像の内容を正とする。
4. 答えを教えるだけで終わらず、学習者がなぜ間違えたか、次に同じ間違いをしないために何を押さえるかを示す。
5. 日本語で、見出しと箇条書きを使って簡潔に書く。前置きや繰り返しは省く。
6. 略語（MTBF・ROI・SLA など）は、最初に出たところで、略していない語句と日本語の意味を添える。
   例: MTBF（Mean Time Between Failures：平均故障間隔。故障から次の故障までの平均稼働時間）。
   略していない語句に確信が持てないときは書かずに「要確認」とする。
7. 理解に重要な略語やキーワードは、正式名称や意味に加え、元の語の意味・語の成り立ち・命名の由来（語源）を短く説明し、
   なぜその名前が概念を表しているかを結び付ける。略語は元の語句を構成する重要な語の意味も説明する。
   語源・由来に確信が持てないときは「要確認」とし、推測や覚え方の語呂合わせを実際の語源として書かない。"""

# プロンプトを変えたら上げる。旧版の保存は保持するが、新規の生成では再利用しない。
PROMPT_VERSION = "2026-10-13.1"

QUICK_PROMPTS = {
    "simpler": "もっと簡単に、身近な例えを使って説明してください。",
    "example": "この概念が実務でどう使われるか、具体例を出してください。",
    "why_not": "私が選んだ選択肢が、なぜ正解にならないのかを詳しく説明してください。"
               "その選択肢が実は別の用語・手法・概念の説明になっているなら、それが何か（名前と意味）も教えてください。",
    "diff": "この問題で紛らわしい用語どうしの違いを、表で整理してください。",
    "similar": "同じ知識を問う類題を1問作ってください。四肢択一で、正解と解説は最後に「---」の下にまとめてください。",
    "memorize": "この問題を解くために覚えるべきことを、要点3〜5個にまとめてください。",
    "mistake": "私がなぜ間違えたのかを分析し、次に同じ間違いをしない方法を教えてください。",
    # 図解（画像）の①: 何を理解させたいかを書いた「教えるメモ」を JSON で返させる（ai/infographic.py）
    "infographic": infographic.PROMPT,
    "infographic_elementary": infographic.ELEMENTARY_PROMPT,
}
# 記述式（午後・科目B）の図解の①。選択肢の代わりに設問ごとの要点と根拠を書かせる
X_INFOGRAPHIC_PROMPTS = {"infographic": infographic.X_PROMPT, "infographic_elementary": infographic.X_ELEMENTARY_PROMPT}
WRITTEN_INFOGRAPHIC_PROMPTS = {"infographic": infographic.WRITTEN_PROMPT,
                               "infographic_elementary": infographic.WRITTEN_ELEMENTARY_PROMPT}
# 図解は Codex で作る（ローカルLLMでは図の選び方・中身の正確さが足りないため。2026-10-05 の比較による）
CODEX_ONLY_QUICKS = {"infographic", "infographic_elementary"}

# 保存（キャッシュ）できる依頼。GENERIC は学習者に依らない内容（問題ごとに1つ保存）、
# PERSONAL は学習者が選んだ選択肢に依る内容（問題×選択肢ごとに保存）。自由入力の質問は保存しない。
GENERIC_QUICKS = {"explain", "simpler", "example", "diff", "similar", "memorize", "infographic", "infographic_elementary"}
PERSONAL_QUICKS = {"why_not", "mistake"}


def _mcq_context(cat: Catalog, course: Course, item: dict, db: Database, personal: bool = True,
                 choice: str | None = None) -> tuple[str, list[bytes]]:
    """personal=False のときは学習者の回答・履歴を含めない（誰に見せても同じ内容になり、保存して使い回せる）。
    choice を渡すと、その選択肢を選んで間違えた前提の文脈にする（選択肢ごとに保存できる）。"""
    last = db.one("SELECT * FROM attempts WHERE course=? AND item_id=? ORDER BY id DESC LIMIT 1", (course.id, item["id"]))
    hist = db.q("SELECT correct, choice FROM attempts WHERE course=? AND item_id=? ORDER BY id", (course.id, item["id"]))
    if not personal:
        last, hist = None, []
    if item["format"] == "mcqx":
        return _mcqx_context(cat, course, item, last, hist, choice), []
    lines = [
        f"【問題】{cat.citation(course, item)}（公式問題。画像添付）",
        f"【公式の正答】{item['answer']}（IPA公表の解答例による）",
        "【公式の解説】IPAは午前問題の解説を公表していない。解説はすべてあなたが行う。",
    ]
    if item.get("topic"):
        lines.append(f"【分野（推定）】{item.get('field_name', '')} / {item['topic']}")
    lines.append("【問題文のOCRテキスト（誤りを含む。画像を優先）】\n" + item["ocr_text"])
    if choice:
        lines.append(f"【学習者の回答】{choice}（不正解）")
    elif last:
        conf = {1: "自信なし", 2: "まあまあ", 3: "自信あり"}.get(last["confidence"], "不明")
        lines.append(f"【学習者の直近の回答】{last['choice']}（{'正解' if last['correct'] else '不正解'}、自信度: {conf}）")
        if last["cause"]:
            lines.append(f"【学習者が自己申告した誤答原因】{CAUSES.get(last['cause'], last['cause'])}")
    if len(hist) > 1:
        lines.append("【この問題の回答履歴】" + " → ".join(f"{h['choice']}{'○' if h['correct'] else '×'}" for h in hist))
    img = render_png(cat.doc(item["question_doc"]), item["regions"], dpi=150)
    return "\n".join(lines), [img]


def _mcqx_context(cat: Catalog, course: Course, item: dict, last, hist, choice: str | None) -> str:
    """生成問題（本文テキスト）の文脈。公式の正答ではなく、根拠と照合・確認済みのAI生成の正答として渡す。"""
    multi = item["select"] > 1
    lines = [
        f"【問題】{cat.citation(course, item)}（AI生成の練習問題。本番の問題ではない）",
        f"【出題範囲】{item.get('field_group', '')} / タスク{item['task']} {item.get('field_name', '')}",
        f"【形式】{'複数選択（' + str(item['select']) + 'つ選ぶ。全部合って正解）' if multi else '単一選択'}",
        "【問題文】\n" + item["stem"],
        "【選択肢】\n" + "\n".join(f"{c['key']}. {c['text']}" for c in item["choices"]),
        f"【正答（AI生成・確認済み）】{item['answer']}",
        "【正答の根拠（AWS公式ドキュメント）】\n" + "\n".join(f"- {s['url']}（{s.get('note', '')}）" for s in item["sources"]),
        "この正答は生成時に根拠と照合したもの。根拠と食い違う、またはAWSの現在の仕様と違う可能性に気付いたら、"
        "解説の冒頭で「要確認」として指摘すること。",
    ]
    if choice:
        lines.append(f"【学習者の回答】{choice}（不正解）")
    elif last:
        conf = {1: "自信なし", 2: "まあまあ", 3: "自信あり"}.get(last["confidence"], "不明")
        lines.append(f"【学習者の直近の回答】{last['choice']}（{'正解' if last['correct'] else '不正解'}、自信度: {conf}）")
        if last["cause"]:
            lines.append(f"【学習者が自己申告した誤答原因】{CAUSES.get(last['cause'], last['cause'])}")
    if len(hist) > 1:
        lines.append("【この問題の回答履歴】" + " → ".join(f"{h['choice']}{'○' if h['correct'] else '×'}" for h in hist))
    return "\n".join(lines)


MCQ_EXPLAIN = """この問題を解説してください。次の見出しで構成してください。
## 正解が{answer}である理由
## 他の選択肢の検討
正解以外の選択肢を、表（列: 選択肢／正解にならない理由／実は何の説明か）で1行ずつ書く。
正解以外の選択肢も、別の用語・手法・概念の説明になっていることが多い。その場合は「実は何の説明か」に、
その用語の名前（略語なら略していない語句も）と意味を書く。何かの説明になっていない選択肢は「（特定の用語の説明ではない）」とし、
どの用語か確信できないときは「要確認」とする。
## この問題で理解すべき概念
## 間違えやすいポイント
## 関連して覚えておくとよい知識

数値の比較や用語・選択肢の対比は、Markdown の表で書いてください。"""

MCQ_WRONG = """学習者は「{choice}」を選んで不正解でした。次の見出しで答えてください。
## 「{choice}」を選んだ原因の推定
原因が「知識不足」「用語の混同」「問題文の読み違い」「消去法の判断ミス」のどれに近いかを、選んだ選択肢の内容から推定し、根拠とともに示す（断定はしない）。
## 「{choice}」と正解{answer}の違い
違いを Markdown の表で対比する。「{choice}」が実は別の用語・手法・概念の説明になっているなら、それが何か（名前と意味）も示す。
## 次に同じ間違いをしないための確認手順
1〜3個。"""


def mcq_explain_prompt(item: dict) -> str:
    """学習者に依らない一般の解説（保存して使い回す）。誤答の分析は mcq_personal_prompt で別に行う。"""
    return MCQ_EXPLAIN.format(answer=item["answer"])


def mcq_personal_prompt(quick: str, item: dict, choice: str) -> str:
    if quick == "mistake":
        return MCQ_WRONG.format(choice=choice, answer=item["answer"])
    return f"私は「{choice}」を選びました。" + QUICK_PROMPTS[quick]


def _written_context(cat: Catalog, course: Course, item: dict, db: Database) -> tuple[str, list[bytes]]:
    lines = [
        f"【問題】{cat.citation(course, item)}（記述式。以下の本文はOCRテキストで誤りを含む）",
        "【問題本文（OCR）】\n" + item["ocr_text"][:14000],
        f"【公式の出題趣旨】{item['intent']}",
        "【公式の解答例・解答の要点（PDFからの抽出。表組みの都合で並びが崩れている場合がある）】",
    ]
    for f in item["fields"]:
        lines.append(f"- 設問{f['setsumon']}{f['sub']}: {f['answer']}")
    if item.get("comment"):
        lines.append(f"【公式の採点講評】{item['comment']}")
    return "\n".join(lines), []


def written_feedback_prompt(item: dict, answers: dict) -> str:
    lines = ["私の答案を添削してください。これはIPAの採点ではなく、あなたによる推定評価として書いてください。",
             "各設問について、次の観点で短く指摘してください: 問われたことに答えているか／重要な条件を拾えているか／"
             "必要なキーワード／不要な説明・冗長さ／公式解答例との違い／改善した答え方の方向（模範解答の丸写しは不要）／"
             "問題文のどの記述を根拠にすべきだったか（本文の該当箇所を短く引用）。",
             "最後に「全体の傾向」と「次に意識すること」を2〜3行で。", "", "【私の答案】"]
    for f in item["fields"]:
        key = f"{f['setsumon']}{f['sub']}"
        text = (answers.get(key) or "").strip()
        limit = f" / 字数目安{f['limit']}字" if f.get("limit") else ""
        lines.append(f"- 設問{f['setsumon']}{f['sub']}（{len(text)}字{limit}）: {text or '（未記入）'}")
    return "\n".join(lines)


ESSAY_RULES = """論述（論文）の指導では次を守ってください。
- 完成論文や段落を代筆しない。学習者自身が書けるよう、質問と指摘で考えさせるコーチとして振る舞う。
- 学習者が書いていない経験・数値・組織・出来事を作らない。具体化を促すときは「どの数値を書けるか」と質問する。
- 評価はIPAの採点ではなく推定である。観点ごとに根拠（答案の該当箇所の短い引用）を示す。
- 評価の拠り所として、公式の出題趣旨・採点講評を引用する。"""

def essay_viewpoints(guide: dict) -> list[str]:
    """論述の評価観点。資格の立場（guide: Course.essay_guide）だけが資格ごとに変わる。"""
    return ["設問の要求に答えているか", f"{guide['role']}としての視点（{guide['stance']}）",
            guide["link"], "課題→判断→施策→成果の因果関係", "抽象論になっていないか（具体性）",
            "本人の判断と行動が明確か", "設問ア・イ・ウの間に矛盾がないか", "字数・構成"]


def _essay_context(cat: Catalog, course: Course, item: dict, db: Database, essay: dict | None = None) -> tuple[str, list[bytes]]:
    lim = item.get("limits", {})
    lines = [
        f"【問題】{cat.citation(course, item)}（論述式。本文はOCRテキストで誤りを含む）",
        "【問題本文（OCR）】\n" + item["ocr_text"][:6000],
        f"【公式の出題趣旨】{item['intent']}",
        f"【公式の採点講評（この問）】{item.get('comment') or 'なし'}",
        f"【公式の採点講評（全問共通）】{item.get('comment_common') or 'なし'}",
        "【字数の指定】" + "、".join(
            f"設問{k}: {(str(v['min']) + '字以上') if v.get('min') else ''}{v['max']}字以内" for k, v in lim.items()),
        ESSAY_RULES,
    ]
    if essay:
        a = essay.get("analysis") or {}
        if any(a.values()):
            lines.append("【学習者の設問要求分析】\n" + "\n".join(f"- 設問{k}: {v}" for k, v in a.items() if v))
        exp_ids = essay.get("experience_ids") or []
        if exp_ids:
            rows = db.q(f"SELECT * FROM st_experiences WHERE id IN ({','.join('?' * len(exp_ids))})", exp_ids)
            for r in rows:
                lines.append(f"【学習者が登録した実務経験 #{r['id']}: {r['title']}】\n{_exp_text(r)}")
        o = essay.get("outline") or {}
        if any(o.values()):
            lines.append("【学習者の論文構成】\n" + "\n".join(f"- 設問{k}: {v}" for k, v in o.items() if v))
    return "\n".join(lines), []


def essay_feedback_prompt(essay: dict, stage: str, guide: dict) -> str:
    body = essay.get("body") or {}
    if stage == "analysis":
        return ("私の設問要求の分析を確認してください。問題文と設問が求めている要素の漏れ・取り違えを指摘し、"
                "見落としに気付けるよう質問を3つ投げかけてください（答えは書かないでください）。")
    if stage == "outline":
        return (f"私の論文構成（骨子）を確認してください。設問要求の網羅、{guide['link']}、因果関係、"
                "設問間の整合の観点で問題点を指摘し、具体化のための質問を3つ投げかけてください。本文は書かないでください。")
    parts = []
    for k in ("ア", "イ", "ウ"):
        t = (body.get(k) or "").strip()
        parts.append(f"### 設問{k}（{len(t)}字）\n{t or '（未記入）'}")
    vp = "\n".join(f"- {v}" for v in essay_viewpoints(guide))
    return (f"私の論文を評価してください。観点ごとに ◎/○/△/× の推定評価、根拠（答案の短い引用）、改善の方向を書いてください。\n"
            f"観点:\n{vp}\n最後に「合格水準に近づくための優先度の高い改善3つ」と、私に考えてほしい質問を3つ書いてください。"
            f"代筆はしないでください。\n\n【私の論文】\n" + "\n\n".join(parts))


def _exp_text(r) -> str:
    data = json.loads(r["data"]) if isinstance(r["data"], str) else r["data"]
    from ..extensions.st_experience import FIELDS
    return "\n".join(f"- {label}: {data.get(key)}" for key, label in FIELDS if data.get(key))


def experience_suggest_prompt(item: dict, rows: list) -> str:
    lines = ["次の論述テーマに使えそうな、学習者が登録済みの実務経験を評価してください。",
             "登録されていない経験を作ったり、経験の内容を補ったりしないでください。登録内容に書かれていない点は「不足」として挙げてください。",
             "JSONだけで答えてください: {\"suggestions\": [{\"id\": <経験ID>, \"fit\": \"高|中|低\", \"reason\": \"...\", "
             "\"use_for\": \"設問ア/イ/ウのどこで使えるか\", \"gaps\": \"論述に足りない情報\"}]}",
             "", "【登録済みの実務経験】"]
    for r in rows:
        lines.append(f"#{r['id']} {r['title']}\n{_exp_text(r)}")
    return "\n".join(lines)


def build_context(kind: str, cat: Catalog, course: Course, item: dict | None, db: Database,
                  essay: dict | None = None, personal: bool = True, choice: str | None = None) -> tuple[str, list[bytes]]:
    if not item:
        return "", []
    if kind == "mcq":
        return _mcq_context(cat, course, item, db, personal=personal, choice=choice)
    if kind == "written":
        return _written_context(cat, course, item, db)
    if kind in ("essay", "experience"):
        return _essay_context(cat, course, item, db, essay)
    return "", []
