"""公開図解をまとめて取り込むコマンド: 解く前に手元へ取り込み、その後は公開先に行かずに出せること。"""
import json

import pytest

import app.main
from app.ai import shared
from tests.test_infographic import BODY, ITEM, PNG, FakeCodex, _wait
from tests.test_shared_infographics import URL, _client, published  # noqa: F401 — fixture
from tools import import_shared_infographics as imp


@pytest.fixture(autouse=True)
def no_dotenv(monkeypatch):
    monkeypatch.setattr(app.main, "load_dotenv", lambda *a, **k: None)  # repo の .env を読まない


def run(tmp_path, *extra):
    return imp.main(["--db", str(tmp_path / "b.db"), "--images", str(tmp_path / "b_images"), *extra])


def shared_rows(tmp_path):
    from app.db import Database
    return Database(tmp_path / "b.db").q("SELECT item_id, key FROM ai_cache WHERE provider=?", (shared.PROVIDER,))


def test_imports_then_shows_without_going_online(tmp_path, monkeypatch, published, capsys):
    out, requests = published
    assert run(tmp_path) == 0
    assert "取り込む 1枚" in capsys.readouterr().out
    assert [(r["item_id"], r["key"]) for r in shared_rows(tmp_path)] == [(ITEM, "infographic:image")]
    assert (tmp_path / "b_images" / json.loads((out / "index.json").read_text("utf-8"))["items"][ITEM]["infographic"]["image"]
            .split("/")[1]).read_bytes() == PNG
    # 取り込んだ後は、公開先に届かなくても出せる（AIも呼ばない）
    def down(url, limit):
        raise OSError("オフライン")
    monkeypatch.setattr(shared, "_get", down)
    shared.reset()
    fake = FakeCodex()
    b = _client(tmp_path, monkeypatch, fake, "b.db", "b_images")
    r = b.post("/api/ai/ask", json={**BODY, "thread": "t1", "cache_only": True}).json()
    assert r["cached"] is True and fake.calls == 0 and fake.image_calls == 0
    assert json.loads(_wait(b, "t1")[-1]["text"])["shared"]["unverified"] is True


def test_second_run_fetches_nothing(tmp_path, published, capsys):
    _, requests = published
    assert run(tmp_path) == 0
    n = len(requests)
    assert run(tmp_path) == 0
    assert "取り込む 0枚" in capsys.readouterr().out.splitlines()[-1] and len(requests) == n


def test_own_infographic_is_kept(tmp_path, monkeypatch, published, capsys):
    monkeypatch.delenv("PASSPATH_SHARED_INFOGRAPHICS_URL")
    b = _client(tmp_path, monkeypatch, FakeCodex(), "b.db", "b_images")
    b.post("/api/ai/ask", json={**BODY, "thread": "t1"})
    _wait(b, "t1")
    shared.reset()
    assert run(tmp_path, "--url", URL) == 0
    assert "自分の図解あり 1" in capsys.readouterr().out and not shared_rows(tmp_path)


def test_dry_run_writes_nothing(tmp_path, published, capsys):
    _, requests = published
    assert run(tmp_path, "--dry-run") == 0
    assert "取り込む 1枚" in capsys.readouterr().out
    assert not shared_rows(tmp_path) and not (tmp_path / "b_images").exists()
    assert all(u.endswith("/index.json") for u in requests)


def test_course_filter(tmp_path, published, capsys):
    assert run(tmp_path, "--course", "ipa-sc") == 0  # ITEM は ST の問題
    assert "取り込む 0枚" in capsys.readouterr().out and not shared_rows(tmp_path)


def test_withdrawn_is_removed(tmp_path, published):
    out, _ = published
    assert run(tmp_path) == 0 and shared_rows(tmp_path)
    index = json.loads((out / "index.json").read_text("utf-8"))
    index["items"].pop(ITEM)
    (out / "index.json").write_text(json.dumps(index, ensure_ascii=False), encoding="utf-8")
    shared.reset()
    assert run(tmp_path) == 0 and not shared_rows(tmp_path)


def test_needs_url(tmp_path, monkeypatch):
    monkeypatch.delenv("PASSPATH_SHARED_INFOGRAPHICS_URL", raising=False)
    assert run(tmp_path) == 2
