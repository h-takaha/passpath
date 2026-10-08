"""AI解説の保存と再利用: 一度作った解説は、次からAIを呼ばずに出す。"""
import base64
import time

import pytest
from fastapi.testclient import TestClient

from app.ai import providers
from app.ai.providers import Result
from app.content.catalog import get_catalog
from app.main import create_app

AUTH = {"Authorization": "Basic " + base64.b64encode(b"admin:pw").decode()}
ITEM = "ipa:2025r07h:st:am2:q04"  # 正答 ア


class FakeProvider:
    name = "local"
    label = "fake"

    def __init__(self):
        self.calls = []

    def generate(self, system, messages, images=None, **_):
        self.calls.append(messages)
        return Result(f"解説{len(self.calls)}\n```mermaid\nflowchart TD\n  A[\"初期投資\"] --> B[\"割引\"]\n```", "local", "fake-model")

    def available(self):
        return {"ok": True, "detail": "fake"}


@pytest.fixture()
def env(tmp_path, monkeypatch):
    monkeypatch.setenv("BASIC_AUTH_PASSWORD", "pw")
    fake = FakeProvider()
    monkeypatch.setitem(providers.PROVIDERS, "local", fake)
    app = create_app(tmp_path / "t.db", get_catalog())
    return TestClient(app, headers=AUTH), fake


def wait_done(c, thread):
    for _ in range(100):
        msgs = c.get(f"/api/ai/thread?thread={thread}").json()["messages"]
        if all(m.get("status") != "pending" for m in msgs):
            return msgs
        time.sleep(0.05)
    raise AssertionError("AIジョブが終わらない")


def ask(c, **kw):
    return c.post("/api/ai/ask", json={"course": "ipa-st", "item_id": ITEM, "kind": "mcq", **kw}).json()


def test_explanation_is_generated_once_then_reused(env):
    c, fake = env
    r1 = ask(c, quick="explain", thread="t1")
    assert r1["cached"] is False
    msgs = wait_done(c, "t1")
    assert len(fake.calls) == 1 and msgs[-1]["text"].startswith("解説1")
    # 学習者の回答・履歴を含めずに作る（誰に見せても同じ内容なので保存して使い回せる）
    assert "学習者" not in fake.calls[0][0]["content"].split("---")[0]

    # 2回目（別のセッション・スレッド）: AIを呼ばずに保存済みを返す
    r2 = ask(c, quick="explain", thread="t2")
    assert r2["cached"] is True and len(fake.calls) == 1
    m = c.get("/api/ai/thread?thread=t2").json()["messages"][-1]
    assert m["cached"] is True and m["text"].startswith("解説1") and m["quick"] == "explain" and m["model"] == "fake-model"

    # 同じスレッドで再度頼んでも、同じメッセージを返して重複させない
    r3 = ask(c, quick="explain", thread="t2")
    assert r3["message_id"] == r2["message_id"] and len(c.get("/api/ai/thread?thread=t2").json()["messages"]) == 2


def test_cache_only_does_not_generate(env):
    c, fake = env
    assert ask(c, quick="explain", thread="t1", cache_only=True) == {"message_id": None, "cached": False, "thread": "t1"}
    assert fake.calls == [] and c.get("/api/ai/thread?thread=t1").json()["messages"] == []


def test_force_regenerates_and_replaces_cache(env):
    c, fake = env
    ask(c, quick="explain", thread="t1")
    wait_done(c, "t1")
    ask(c, quick="explain", thread="t1", force=True)
    wait_done(c, "t1")
    assert len(fake.calls) == 2
    ask(c, quick="explain", thread="t3")
    assert c.get("/api/ai/thread?thread=t3").json()["messages"][-1]["text"].startswith("解説2")


def test_mistake_analysis_is_saved_per_choice(env):
    c, fake = env
    assert ask(c, quick="mistake", thread="t1").get("detail")  # 間違えていなければ分析できない
    # 通常の演習で「イ」と誤答
    sid = c.post("/api/courses/ipa-st/practice", json={"subject": "A2", "exam": "2025r07h", "count": 25, "order": "number"}).json()["session_id"]
    c.post(f"/api/sessions/{sid}/answer", json={"item_id": ITEM, "choice": "イ"})
    ask(c, quick="mistake", thread="t1")
    wait_done(c, "t1")
    assert "「イ」" in fake.calls[-1][0]["content"]
    n = len(fake.calls)
    ask(c, quick="mistake", thread="t2")  # 同じ選択肢 → 保存済み
    assert len(fake.calls) == n
    # 別の機会に「ウ」と誤答 → 別の保存
    sid2 = c.post("/api/courses/ipa-st/practice", json={"subject": "A2", "exam": "2025r07h", "count": 25, "order": "number"}).json()["session_id"]
    c.post(f"/api/sessions/{sid2}/answer", json={"item_id": ITEM, "choice": "ウ"})
    ask(c, quick="mistake", thread="t4")
    wait_done(c, "t4")
    assert len(fake.calls) == n + 1 and "「ウ」" in fake.calls[-1][0]["content"]


def test_free_questions_are_not_cached(env):
    c, fake = env
    ask(c, text="NPVとの違いは？", thread="t1")
    wait_done(c, "t1")
    ask(c, text="NPVとの違いは？", thread="t2")
    wait_done(c, "t2")
    assert len(fake.calls) == 2


def test_explain_prompt_asks_what_wrong_options_describe():
    from app.ai.prompts import QUICK_PROMPTS, mcq_explain_prompt, mcq_personal_prompt
    item = get_catalog().items[ITEM]
    # 正解以外の選択肢も、別の用語の説明であることが多い。それが何かも解説させる
    assert "実は何の説明か" in mcq_explain_prompt(item)
    assert "別の用語" in QUICK_PROMPTS["why_not"] and "別の用語" in mcq_personal_prompt("mistake", item, "イ")


def test_delete_saved_explanation_removes_it_and_its_cache(env):
    c, fake = env
    ask(c, quick="explain", thread="t1")
    m = wait_done(c, "t1")[-1]
    ask(c, text="補足の質問", thread="t1")
    wait_done(c, "t1")
    r = c.delete(f"/api/ai/messages/{m['id']}")
    assert r.status_code == 200 and r.json()["deleted_cache"] == 1 and len(r.json()["deleted_messages"]) == 2
    # 解説と、それを頼んだ質問が消え、後の会話は残る
    left = c.get("/api/ai/thread?thread=t1").json()["messages"]
    assert [x["text"] for x in left if x["role"] == "user"] == ["補足の質問"] and len(left) == 2
    # 保存も消えたので、次に開いても出てこない。頼み直せば作り直す
    assert ask(c, quick="explain", thread="t2", cache_only=True)["message_id"] is None
    assert ask(c, quick="explain", thread="t2")["cached"] is False
    wait_done(c, "t2")
    assert len(fake.calls) == 3


def test_delete_rejects_user_messages_unknown_ids_and_pending(env, monkeypatch):
    import threading
    c, fake = env
    ask(c, text="質問", thread="t1")
    msgs = wait_done(c, "t1")
    assert c.delete(f"/api/ai/messages/{msgs[0]['id']}").status_code == 404  # 質問だけは消さない
    assert c.delete("/api/ai/messages/99999").status_code == 404

    gate = threading.Event()
    real = fake.generate
    monkeypatch.setattr(fake, "generate", lambda *a, **k: (gate.wait(5), real(*a, **k))[1])
    pending = ask(c, quick="explain", thread="t2")["message_id"]
    assert c.delete(f"/api/ai/messages/{pending}").status_code == 409  # 作り終えると保存し直されるので消さない
    gate.set()
    wait_done(c, "t2")
    assert c.delete(f"/api/ai/messages/{pending}").status_code == 200
