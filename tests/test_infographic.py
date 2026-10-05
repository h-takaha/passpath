"""図解（インフォグラフィック）: AIの JSON を検証して描ける図だけを残すこと、Codex で作って保存・再利用すること。"""
import base64
import json
import time
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.ai import infographic, providers
from app.ai.providers import Result
from app.content.catalog import get_catalog
from app.main import create_app

FIXTURE = json.loads((Path(__file__).parent / "fixtures" / "infographic_all_types.json").read_text("utf-8"))
AUTH = {"Authorization": "Basic " + base64.b64encode(b"admin:pw").decode()}


def test_fixture_covers_all_types_and_each_is_drawable():
    assert {p["type"] for p in FIXTURE["panels"]} == set(infographic.PANEL_TYPES)
    for p in FIXTURE["panels"]:
        assert infographic._panel_ok(p), p["type"]


def test_normalize_keeps_drawable_unique_panels_up_to_four():
    d = infographic.normalize("説明文\n```json\n" + json.dumps(FIXTURE, ensure_ascii=False) + "\n```")
    assert [p["type"] for p in d["panels"]] == ["flow", "process", "relation", "comparison"]


def test_normalize_drops_broken_panels():
    raw = {"title": "t", "summary": "s", "panels": [
        {"type": "chart", "title": "a", "caption": "c", "chart": {"kind": "bar", "series": [{"name": "x", "values": [1, 2]}]}},  # labels なし
        {"type": "comparison", "title": "b", "caption": "c", "columns": ["A", "B"], "rows": [{"label": "r", "values": ["1"]}]},  # 列数違い
        {"type": "unknown", "title": "z", "caption": "c"},
        {"type": "cycle", "title": "PDCA", "caption": "c", "steps": [{"label": "P"}, {"label": "D"}]},
        {"type": "cycle", "title": "重複", "caption": "c", "steps": [{"label": "A"}, {"label": "B"}]},
    ]}
    d = infographic.normalize(json.dumps(raw, ensure_ascii=False))
    assert [p["title"] for p in d["panels"]] == ["PDCA"]
    with pytest.raises(ValueError):
        infographic.normalize(json.dumps({"title": "t", "summary": "s", "panels": raw["panels"][:3]}))


PNG = bytes.fromhex("89504e470d0a1a0a") + b"0" * 64  # PNG の先頭8バイト＋詰め物（中身は検査しない）


class FakeCodex:
    name = "codex"
    label = "fake codex"

    def __init__(self, image_fails=False):
        self.calls = 0
        self.image_calls = 0
        self.image_fails = image_fails
        self.last_image_prompt = ""

    def generate(self, system, messages, images=None, **_):
        self.calls += 1
        return Result(json.dumps(FIXTURE, ensure_ascii=False), "codex", "fake-codex")

    def generate_image(self, prompt, **_):
        self.image_calls += 1
        self.last_image_prompt = prompt
        if self.image_fails:
            raise providers.ProviderError("画像生成に失敗（テスト）")
        return PNG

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


BODY = {"course": "ipa-st", "item_id": "ipa:2025r07h:st:am2:q04", "kind": "mcq", "quick": "infographic", "provider": "local"}


def test_infographic_image_is_made_by_codex_saved_and_reused(tmp_path, monkeypatch):
    fake = FakeCodex()
    c = _app(tmp_path, monkeypatch, fake)
    c.post("/api/ai/ask", json={**BODY, "thread": "t1"})
    m = _wait(c, "t1")[-1]
    assert m["quick"] == "infographic" and m["provider"] == "codex"  # ローカルを選んでいても Codex
    content = json.loads(m["text"])
    assert content["image"].endswith(".png") and len(content["spec"]["panels"]) == 4
    assert "「" in fake.last_image_prompt and "一字一句" in fake.last_image_prompt  # 検証済みの中身から指示を作る
    # 中身は材料として渡し、構図や図の形は画像生成に任せる（清書しただけの画像にしない）
    assert "伝える材料" in fake.last_image_prompt and "自由" in fake.last_image_prompt
    r = c.get(f"/api/ai/images/{content['image']}")
    assert r.status_code == 200 and r.content == PNG
    # 2回目は Codex を呼ばずに保存済みを出す
    assert c.post("/api/ai/ask", json={**BODY, "thread": "t2"}).json()["cached"] is True
    assert fake.calls == 1 and fake.image_calls == 1


def test_image_failure_falls_back_and_is_not_cached(tmp_path, monkeypatch):
    fake = FakeCodex(image_fails=True)
    c = _app(tmp_path, monkeypatch, fake)
    c.post("/api/ai/ask", json={**BODY, "thread": "t1"})
    content = json.loads(_wait(c, "t1")[-1]["text"])
    assert content["image"] is None and content["spec"]["panels"] and "失敗" in content["image_error"]
    # 画像は保存しないので、次は作り直す（図の中身は保存済みを使い、Codex の文章生成は呼ばない）
    fake.image_fails = False
    r = c.post("/api/ai/ask", json={**BODY, "thread": "t2"}).json()
    assert r["cached"] is False
    assert json.loads(_wait(c, "t2")[-1]["text"])["image"]
    assert fake.calls == 1 and fake.image_calls == 2


def test_image_route_rejects_other_names(tmp_path, monkeypatch):
    c = _app(tmp_path, monkeypatch, FakeCodex())
    for bad in ["..%2Fstudy.db", "x.png", "abc.jpg"]:
        assert c.get(f"/api/ai/images/{bad}").status_code == 404
