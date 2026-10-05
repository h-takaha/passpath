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


class FakeCodex:
    name = "codex"
    label = "fake codex"

    def __init__(self):
        self.calls = 0

    def generate(self, system, messages, images=None):
        self.calls += 1
        return Result(json.dumps(FIXTURE, ensure_ascii=False), "codex", "fake-codex")

    def available(self):
        return {"ok": True, "detail": "fake"}


def test_infographic_is_made_by_codex_and_reused(tmp_path, monkeypatch):
    monkeypatch.setenv("BASIC_AUTH_PASSWORD", "pw")
    fake = FakeCodex()
    monkeypatch.setitem(providers.PROVIDERS, "codex", fake)
    c = TestClient(create_app(tmp_path / "t.db", get_catalog()), headers=AUTH)
    body = {"course": "ipa-st", "item_id": "ipa:2025r07h:st:am2:q04", "kind": "mcq", "quick": "infographic", "provider": "local"}
    r = c.post("/api/ai/ask", json={**body, "thread": "t1"}).json()
    for _ in range(100):
        msgs = c.get("/api/ai/thread?thread=t1").json()["messages"]
        if msgs[-1]["status"] != "pending":
            break
        time.sleep(0.05)
    m = msgs[-1]
    assert fake.calls == 1 and m["provider"] == "codex" and m["quick"] == "infographic"  # ローカルを選んでいても Codex で作る
    assert len(json.loads(m["text"])["panels"]) == 4  # 検証済みの JSON が保存される
    assert c.post("/api/ai/ask", json={**body, "thread": "t2"}).json()["cached"] is True and fake.calls == 1
