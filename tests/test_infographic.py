"""図解（画像）: 教えるメモを検証すること（公式の正答と食い違うメモは使わない）、Codex で作って保存・再利用すること。"""
import base64
import json
import time

import pytest
from fastapi.testclient import TestClient

from app.ai import infographic, providers
from app.ai.providers import Result
from app.content.catalog import get_catalog
from app.main import create_app

AUTH = {"Authorization": "Basic " + base64.b64encode(b"admin:pw").decode()}
ITEM = "ipa:2025r07h:st:am2:q04"  # 正答 ア
MEMO = {
    "title": "DCF法で現在価値を求める",
    "goal": "将来のキャッシュフローを割り引いて合計する手順を理解し、選択肢の数値を自分で確かめられる。",
    "core": ["現在価値＝将来の金額÷(1＋割引率)^年数", "年ごとに割り引いてから合計する"],
    "example": "1年後の100は 100÷1.2＝83",
    "options": [{"label": "イ", "claim": "2年後は71", "is_answer": False, "reason": "正しくは 100÷1.2²＝69",
                 "describes": "割引率を年数で掛けた単利の計算"},
                {"label": "ア", "claim": "83・69・57、合計59", "is_answer": True, "reason": "年ごとに割り引いた値と一致する"}],
    "answer": "ア",
    "pitfalls": ["割引率をそのまま引かない"],
}


def test_normalize_keeps_memo_and_orders_options():
    m = infographic.normalize("説明\n```json\n" + json.dumps(MEMO, ensure_ascii=False) + "\n```", "ア")
    assert m["answer"] == "ア" and [o["label"] for o in m["options"]] == ["ア", "イ"] and m["core"] == MEMO["core"]


@pytest.mark.parametrize("change, official", [
    ({"answer": "イ"}, "ア"),                                         # 公式の正答と食い違う
    ({"options": [dict(MEMO["options"][1], is_answer=False)]}, "ア"),  # 正答とした選択肢の判断が食い違う
    ({"core": []}, "ア"),                                             # 理解の中身が無い
])
def test_normalize_rejects_memo_that_cannot_be_trusted(change, official):
    with pytest.raises(ValueError):
        infographic.normalize(json.dumps({**MEMO, **change}, ensure_ascii=False), official)


def test_image_prompt_is_purpose_and_memo_without_layout():
    p = infographic.to_image_prompt(infographic.normalize(json.dumps(MEMO, ensure_ascii=False), "ア"))
    assert "理解を深める" in p and "自由" in p and "理解してほしいこと" in p
    assert MEMO["core"][0] in p and "主張: 2年後は71" in p  # 選択肢の主張と理由を分けて渡す
    assert "略していない語句" in p and "略していない語句" in infographic.PROMPT  # 略語は正式な語句と意味を添える
    assert "実は: 割引率を年数で掛けた単利の計算" in p  # 正答以外の選択肢が何の説明かも渡す
    for layout_word in ("比較図", "フロー図", "マトリクス", "配置"):  # 図の種類や配置は渡さない
        assert layout_word not in p


PNG = bytes.fromhex("89504e470d0a1a0a") + b"0" * 64  # PNG の先頭8バイト＋詰め物（中身は検査しない）


class FakeCodex:
    name = "codex"
    label = "fake codex"

    def __init__(self, image_fails=False, memo=MEMO):
        self.calls = 0
        self.image_calls = 0
        self.image_fails = image_fails
        self.memo = memo
        self.last_image_prompt = ""
        self.last_messages = []

    def generate(self, system, messages, images=None, **_):
        self.calls += 1
        self.last_messages = messages
        return Result(json.dumps(self.memo, ensure_ascii=False), "codex", "fake-codex")

    def generate_image(self, prompt, **_):
        self.image_calls += 1
        self.last_image_prompt = prompt
        if self.image_fails:
            raise providers.ProviderError("画像生成に失敗（テスト）")
        return PNG + (b"elementary" if "小学生向け" in prompt else b"")

    def available(self):
        return {"ok": True, "detail": "fake"}


def _app(tmp_path, monkeypatch, fake):
    monkeypatch.setenv("BASIC_AUTH_PASSWORD", "pw")
    monkeypatch.setitem(providers.PROVIDERS, "codex", fake)
    from app.ai import service
    monkeypatch.setattr(service, "AI_IMAGES", tmp_path / "ai_images")
    return TestClient(create_app(tmp_path / "t.db", get_catalog()), headers=AUTH)


def _wait(c, thread):
    for _ in range(200):
        msgs = c.get(f"/api/ai/thread?thread={thread}").json()["messages"]
        if msgs and msgs[-1]["status"] != "pending":
            return msgs
        time.sleep(0.05)
    raise AssertionError("ジョブが終わらない")


BODY = {"course": "ipa-st", "item_id": ITEM, "kind": "mcq", "quick": "infographic", "provider": "local"}


def test_infographic_image_is_made_by_codex_saved_and_reused(tmp_path, monkeypatch):
    fake = FakeCodex()
    c = _app(tmp_path, monkeypatch, fake)
    c.post("/api/ai/ask", json={**BODY, "thread": "t1"})
    m = _wait(c, "t1")[-1]
    assert m["quick"] == "infographic" and m["provider"] == "codex"  # ローカルを選んでいても Codex
    content = json.loads(m["text"])
    assert content["image"].endswith(".png") and content["memo"]["answer"] == "ア"
    assert MEMO["core"][0] in fake.last_image_prompt
    r = c.get(f"/api/ai/images/{content['image']}")
    assert r.status_code == 200 and r.content == PNG
    # 2回目は Codex を呼ばずに保存済みを出す
    assert c.post("/api/ai/ask", json={**BODY, "thread": "t2"}).json()["cached"] is True
    assert fake.calls == 1 and fake.image_calls == 1
    # 作り直すと、メモから作り直す
    c.post("/api/ai/ask", json={**BODY, "thread": "t2", "force": True})
    _wait(c, "t2")
    assert fake.calls == 2 and fake.image_calls == 2


def test_image_failure_falls_back_to_memo_and_is_not_cached(tmp_path, monkeypatch):
    fake = FakeCodex(image_fails=True)
    c = _app(tmp_path, monkeypatch, fake)
    c.post("/api/ai/ask", json={**BODY, "thread": "t1"})
    content = json.loads(_wait(c, "t1")[-1]["text"])
    assert content["image"] is None and content["memo"]["core"] and "失敗" in content["image_error"]
    # 画像は保存しないので、次は作り直す（メモは保存済みを使い、Codex の文章生成は呼ばない）
    fake.image_fails = False
    r = c.post("/api/ai/ask", json={**BODY, "thread": "t2"}).json()
    assert r["cached"] is False
    assert json.loads(_wait(c, "t2")[-1]["text"])["image"]
    assert fake.calls == 1 and fake.image_calls == 2


def test_image_failure_is_retried_in_the_same_thread(tmp_path, monkeypatch):
    # 同じ問を開き直す・一括生成を再開するときは同じスレッドに依頼する。画像の無い結果を「既にある」として返さない
    fake = FakeCodex(image_fails=True)
    c = _app(tmp_path, monkeypatch, fake)
    failed = c.post("/api/ai/ask", json={**BODY, "thread": "t1"}).json()["message_id"]
    assert json.loads(_wait(c, "t1")[-1]["text"])["image"] is None
    fake.image_fails = False
    r = c.post("/api/ai/ask", json={**BODY, "thread": "t1"}).json()
    assert r["message_id"] != failed and not r.get("reused")
    assert json.loads(_wait(c, "t1")[-1]["text"])["image"]
    assert fake.calls == 1 and fake.image_calls == 2  # メモは保存済みを使い、画像だけ作り直す
    # 画像ができた後は、同じスレッドの依頼にそれを返す
    assert c.post("/api/ai/ask", json={**BODY, "thread": "t1"}).json()["reused"] is True
    assert fake.image_calls == 2


def test_saved_image_survives_prompt_version_change(tmp_path, monkeypatch):
    from app.ai import service
    fake = FakeCodex()
    c = _app(tmp_path, monkeypatch, fake)
    c.post("/api/ai/ask", json={**BODY, "thread": "old"})
    old = _wait(c, "old")[-1]
    monkeypatch.setattr(service, "PROMPT_VERSION", "future")
    result = c.post("/api/ai/ask", json={**BODY, "thread": "new", "cache_only": True}).json()
    assert result["cached"] is True
    assert _wait(c, "new")[-1]["text"] == old["text"]
    assert fake.calls == fake.image_calls == 1


def test_memo_contradicting_official_answer_is_an_error_and_not_drawn(tmp_path, monkeypatch):
    fake = FakeCodex(memo={**MEMO, "answer": "イ", "options": []})
    c = _app(tmp_path, monkeypatch, fake)
    c.post("/api/ai/ask", json={**BODY, "thread": "t1"})
    m = _wait(c, "t1")[-1]
    assert m["status"] == "error" and "公式の正答" in m["error"]
    assert fake.image_calls == 0  # 食い違うメモからは画像を作らない


def test_image_route_rejects_other_names(tmp_path, monkeypatch):
    c = _app(tmp_path, monkeypatch, FakeCodex())
    for bad in ["..%2Fstudy.db", "x.png", "abc.jpg"]:
        assert c.get(f"/api/ai/images/{bad}").status_code == 404


def test_delete_infographic_removes_memo_and_unused_image(tmp_path, monkeypatch):
    fake = FakeCodex()
    c = _app(tmp_path, monkeypatch, fake)
    c.post("/api/ai/ask", json={**BODY, "thread": "t1"})
    m1 = _wait(c, "t1")[-1]
    c.post("/api/ai/ask", json={**BODY, "thread": "t2"})  # 保存済みを別の会話で表示
    m2 = _wait(c, "t2")[-1]
    image = tmp_path / "ai_images" / json.loads(m1["text"])["image"]

    # 別の会話にまだ出ている画像は残す
    r = c.delete(f"/api/ai/messages/{m1['id']}").json()
    assert r["deleted_cache"] == 2 and r["deleted_images"] == [] and image.exists()
    r = c.delete(f"/api/ai/messages/{m2['id']}").json()
    assert r["deleted_cache"] == 0 and r["deleted_images"] == [image.name] and not image.exists()

    # メモも消えたので、頼み直すとメモから作り直す
    c.post("/api/ai/ask", json={**BODY, "thread": "t3"})
    _wait(c, "t3")
    assert fake.calls == 2 and fake.image_calls == 2


def test_elementary_infographic_is_independent_and_keeps_existing_diagram(tmp_path, monkeypatch):
    fake = FakeCodex()
    c = _app(tmp_path, monkeypatch, fake)
    c.post("/api/ai/ask", json={**BODY, "thread": "both"})
    original = _wait(c, "both")[-1]
    original_content = json.loads(original["text"])
    assert "小学生向け" not in fake.last_image_prompt

    body = {**BODY, "quick": "infographic_elementary"}
    # 保存済みのみの自動表示は、まだ無い小学生向けの生成を始めない
    assert c.post("/api/ai/ask", json={**body, "thread": "auto", "cache_only": True}).json()["message_id"] is None
    assert fake.calls == fake.image_calls == 1
    c.post("/api/ai/ask", json={**body, "thread": "both"})
    elementary = _wait(c, "both")[-1]
    assert elementary["quick"] == "infographic_elementary" and elementary["provider"] == "codex"
    assert "図解（小学生向け）" in _wait(c, "both")[-2]["text"]
    assert "小学校高学年" in fake.last_messages[0]["content"]
    assert "途中の計算" in fake.last_image_prompt and "専門知識なし" in fake.last_image_prompt
    assert fake.calls == fake.image_calls == 2  # 通常のメモ・画像を流用しない
    assert json.loads(elementary["text"])["image"] != original_content["image"]

    # どちらも別スレッドで保存済みを再利用できる
    for quick in ("infographic", "infographic_elementary"):
        assert c.post("/api/ai/ask", json={**BODY, "quick": quick, "thread": "saved"}).json()["cached"] is True
    assert fake.calls == fake.image_calls == 2
    c.post("/api/ai/ask", json={**body, "thread": "both", "force": True})
    rebuilt = _wait(c, "both")[-1]
    assert fake.calls == fake.image_calls == 3  # 小学生向けの作り直しは専用メモから
    assert c.delete(f"/api/ai/messages/{rebuilt['id']}").json()["deleted_cache"] == 2
    assert c.post("/api/ai/ask", json={**BODY, "thread": "original-kept"}).json()["cached"] is True
    assert c.get(f"/api/ai/images/{original_content['image']}").content == PNG
    # 小学生向けのメモも削除されたので、再依頼はメモから生成する
    c.post("/api/ai/ask", json={**body, "thread": "new-elementary"})
    _wait(c, "new-elementary")
    assert fake.calls == fake.image_calls == 4


def test_elementary_image_failure_retries_its_own_memo(tmp_path, monkeypatch):
    fake = FakeCodex(image_fails=True)
    c = _app(tmp_path, monkeypatch, fake)
    body = {**BODY, "quick": "infographic_elementary"}
    c.post("/api/ai/ask", json={**body, "thread": "failed"})
    content = json.loads(_wait(c, "failed")[-1]["text"])
    assert content["image"] is None and content["memo"]["answer"] == "ア"
    fake.image_fails = False
    c.post("/api/ai/ask", json={**body, "thread": "retry"})
    assert json.loads(_wait(c, "retry")[-1]["text"])["image"]
    assert fake.calls == 1 and fake.image_calls == 2


def test_elementary_memo_must_match_official_answer(tmp_path, monkeypatch):
    fake = FakeCodex(memo={**MEMO, "answer": "イ", "options": []})
    c = _app(tmp_path, monkeypatch, fake)
    c.post("/api/ai/ask", json={**BODY, "quick": "infographic_elementary", "thread": "wrong"})
    assert _wait(c, "wrong")[-1]["status"] == "error"
    assert fake.image_calls == 0


WRITTEN_ITEM = "ipa:2016h28a:sc:pm1:q1"
WRITTEN_MEMO = {
    "title": "組込み機器のSSHを守る",
    "goal": "事例のどこに着目すれば、組込み機器の認証と鍵の弱点を設問ごとに説明できるかを理解する。",
    "core": ["SSH（Secure Shell）のホスト鍵はサーバの真正性を示す", "パスワード認証を無効にすると辞書攻撃が効かない"],
    "setsumon": [{"label": "設問2(2)", "asks": "パスワード強度に依存しない認証方式", "point": "公開鍵認証を有効にしパスワード認証を無効にする",
                  "basis": "本文の辞書攻撃の記述"},
                 {"label": "設問3(2)", "asks": "同じホスト鍵による攻撃", "point": "中間者攻撃でなりすましに気付けない"}],
    "pitfalls": ["公開鍵認証を有効にするだけでは足りない"],
}
WRITTEN_BODY = {"course": "ipa-sc", "item_id": WRITTEN_ITEM, "kind": "written", "quick": "infographic", "provider": "local"}


def test_normalize_written_keeps_setsumon_and_rejects_empty():
    memo = infographic.normalize_written(json.dumps(WRITTEN_MEMO, ensure_ascii=False))
    assert [q["label"] for q in memo["setsumon"]] == ["設問2(2)", "設問3(2)"] and "options" not in memo
    with pytest.raises(ValueError):
        infographic.normalize_written(json.dumps({**WRITTEN_MEMO, "setsumon": []}, ensure_ascii=False))
    prompt = infographic.to_image_prompt(memo)
    assert "記述式" in prompt and "設問3(2)" in prompt and "中間者攻撃" in prompt and "選択肢の検討" not in prompt


def test_written_infographic_is_made_from_official_answers_and_saved(tmp_path, monkeypatch):
    fake = FakeCodex(memo=WRITTEN_MEMO)
    c = _app(tmp_path, monkeypatch, fake)
    c.post("/api/ai/ask", json={**WRITTEN_BODY, "thread": "w1"})
    m = _wait(c, "w1")[-1]
    assert m["status"] == "done" and m["quick"] == "infographic" and m["provider"] == "codex"
    content = json.loads(m["text"])
    assert content["image"].endswith(".png") and content["memo"]["setsumon"][0]["label"] == "設問2(2)"
    sent = fake.last_messages[0]["content"]
    assert "公式の解答例" in sent and "設問ごと" in sent  # 解答例を文脈に、記述用のメモを依頼する
    # 提出後の自動表示（cache_only）は AI を呼ばずに保存済みを出す
    r = c.post("/api/ai/ask", json={**WRITTEN_BODY, "thread": "w2", "cache_only": True}).json()
    assert r["cached"] is True and fake.calls == 1 and fake.image_calls == 1


def test_written_infographic_without_setsumon_is_an_error(tmp_path, monkeypatch):
    fake = FakeCodex(memo={**WRITTEN_MEMO, "setsumon": []})
    c = _app(tmp_path, monkeypatch, fake)
    c.post("/api/ai/ask", json={**WRITTEN_BODY, "thread": "w3"})
    m = _wait(c, "w3")[-1]
    assert m["status"] == "error" and fake.image_calls == 0


def test_infographic_is_refused_for_essays(tmp_path, monkeypatch):
    c = _app(tmp_path, monkeypatch, FakeCodex())
    item = "ipa:2025r07h:st:pm2:q1"
    r = c.post("/api/ai/ask", json={"course": "ipa-st", "item_id": item, "kind": "essay", "quick": "infographic"})
    assert r.status_code in (400, 404)


# 生成問題（mcqx: AWS。選択肢 A〜E、複数選択あり）の図解
X_ITEM = "gen:aws-saa:2026g02:q03"  # 2つ選ぶ。正答 A・B
X_MEMO = {
    "title": "高可用性の組み合わせ", "goal": "可用性を上げる構成を自分で選べる。", "core": ["複数AZに分散する"],
    "options": [{"label": "C", "claim": "単一AZ", "is_answer": False, "reason": "AZ障害で止まる"},
                {"label": "B", "claim": "Multi-AZ", "is_answer": True, "reason": "自動で切り替わる"},
                {"label": "A", "claim": "ALB＋複数AZ", "is_answer": True, "reason": "AZ障害でも振り分けが続く"}],
    "answer": ["B", "A"],
}
LABELS = ["A", "B", "C", "D", "E"]


def test_normalize_x_accepts_all_answers_in_any_order():
    m = infographic.normalize_x(json.dumps(X_MEMO, ensure_ascii=False), "A,B", LABELS)
    assert m["answer"] == "A、B" and [o["label"] for o in m["options"]] == ["A", "B", "C"]
    assert "正答は A、B" in infographic.to_image_prompt(m)


@pytest.mark.parametrize("change", [
    {"answer": ["A"]},                    # 複数選択の正答が欠けている
    {"answer": ["A", "B", "C"]},          # 正答でない選択肢まで含む
    {"answer": ["ア"]},                    # 選択肢に無い記号
    {"options": [dict(X_MEMO["options"][0], is_answer=True)] + X_MEMO["options"][1:]},  # 判断が正答と食い違う
])
def test_normalize_x_rejects_memo_that_cannot_be_trusted(change):
    with pytest.raises(ValueError):
        infographic.normalize_x(json.dumps({**X_MEMO, **change}, ensure_ascii=False), ["A", "B"], LABELS)


def test_generated_question_prompt_uses_letters_and_not_official_answer():
    assert "ア〜エ" not in infographic.X_PROMPT and "公式の正答" not in infographic.X_PROMPT
    assert "示された正答" in infographic.X_PROMPT and "示された正答" in infographic.X_ELEMENTARY_PROMPT


def test_infographic_for_generated_question(tmp_path, monkeypatch):
    fake = FakeCodex(memo=X_MEMO)
    c = _app(tmp_path, monkeypatch, fake)
    body = {"course": "aws-saa", "item_id": X_ITEM, "kind": "mcq", "quick": "infographic", "provider": "local", "thread": "x1"}
    assert c.post("/api/ai/ask", json=body).status_code == 200
    m = _wait(c, "x1")[-1]
    content = json.loads(m["text"])
    assert content["image"].endswith(".png") and content["memo"]["answer"] == "A、B"
    assert "示された正答" in fake.last_messages[-1]["content"]  # 生成問題用のメモの依頼
    assert "正答（AI生成・確認済み）】A,B" in json.dumps(fake.last_messages, ensure_ascii=False)  # 文脈は生成問題の形
