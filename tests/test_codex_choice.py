"""Codex のモデルと推論の深さを画面から選ぶ: 一覧は Codex CLI のものを使い、一覧に無い値は CLI に渡さない。"""
import base64
import json
import time

import pytest
from fastapi.testclient import TestClient

from app.ai import providers
from app.ai.providers import Result
from app.content.catalog import get_catalog
from app.main import create_app

AUTH = {"Authorization": "Basic " + base64.b64encode(b"admin:pw").decode()}
ITEM = "ipa:2025r07h:st:am2:q04"
LEVELS = lambda *es: [{"effort": e, "description": ""} for e in es]  # noqa: E731
CACHE = {"models": [
    {"slug": "m-fast", "display_name": "M-Fast", "visibility": "list", "priority": 2,
     "default_reasoning_level": "low", "supported_reasoning_levels": LEVELS("low", "medium", "high", "ultra")},
    {"slug": "gpt-6-luna", "display_name": "GPT-6-Luna", "visibility": "list", "priority": 1,
     "default_reasoning_level": "medium", "supported_reasoning_levels": LEVELS("low", "medium", "high", "xhigh", "max")},
    {"slug": "m-hidden", "display_name": "Hidden", "visibility": "hide", "priority": 0,
     "default_reasoning_level": "medium", "supported_reasoning_levels": LEVELS("medium")},
]}


@pytest.fixture()
def codex_home(tmp_path, monkeypatch):
    (tmp_path / "models_cache.json").write_text(json.dumps(CACHE), "utf-8")
    monkeypatch.setattr(providers, "CODEX_HOME", tmp_path)
    monkeypatch.setattr(providers, "CODEX_MODEL", "gpt-6-luna")
    monkeypatch.setattr(providers, "CODEX_EFFORT", "medium")
    return tmp_path


def test_model_list_follows_codex_cli(codex_home):
    models = providers.codex_models()
    assert [m["id"] for m in models] == ["gpt-6-luna", "m-fast"]  # 表示順は CLI の priority、隠しモデルは出さない
    assert "ultra" not in models[1]["efforts"]                      # 作業を分担させる深さは選ばせない


def test_unknown_values_fall_back_to_defaults(codex_home):
    assert providers.codex_choice("m-fast", "high") == ("m-fast", "high")
    assert providers.codex_choice("m-fast", "max") == ("m-fast", "low")           # そのモデルに無い深さ → モデルの既定
    assert providers.codex_choice("m-fast", "ultra") == ("m-fast", "low")
    assert providers.codex_choice("rm -rf", "high") == ("gpt-6-luna", "high")     # 一覧に無いモデル → 既定のモデル
    assert providers.codex_choice(None, None) == ("gpt-6-luna", "medium")


def test_list_without_cache_still_offers_default(tmp_path, monkeypatch):
    monkeypatch.setattr(providers, "CODEX_HOME", tmp_path / "missing")
    models = providers.codex_models()
    assert [m["id"] for m in models] == [providers.CODEX_MODEL]


class FakeCodex:
    name = "codex"
    label = "fake codex"

    def __init__(self):
        self.codex = []

    def generate(self, system, messages, images=None, codex=None):
        self.codex.append(codex)
        model, effort = providers.codex_choice(**(codex or {}))
        return Result("解説", "codex", f"{model} {effort}")


def test_selected_model_reaches_codex_and_is_shown(codex_home, tmp_path, monkeypatch):
    monkeypatch.setenv("BASIC_AUTH_PASSWORD", "pw")
    fake = FakeCodex()
    monkeypatch.setitem(providers.PROVIDERS, "codex", fake)
    c = TestClient(create_app(tmp_path / "t.db", get_catalog()), headers=AUTH)
    d = c.get("/api/ai/codex/models").json()
    assert d["default"] == {"model": "gpt-6-luna", "effort": "medium"} and d["models"][0]["id"] == "gpt-6-luna"

    c.post("/api/ai/ask", json={"course": "ipa-st", "item_id": ITEM, "kind": "mcq", "thread": "t", "text": "なぜ？",
                                "provider": "codex", "codex_model": "m-fast", "codex_effort": "high"})
    for _ in range(100):
        msgs = c.get("/api/ai/thread?thread=t").json()["messages"]
        if msgs[-1]["status"] != "pending":
            break
        time.sleep(0.05)
    assert fake.codex == [{"model": "m-fast", "effort": "high"}]
    assert msgs[-1]["model"] == "m-fast high"  # どのモデル・深さで作ったかを解説に残す
