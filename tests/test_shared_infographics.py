"""公開図解: 自分で作った図解を書き出し、別の利用者がそれを（自分で作る前に）使えること。使えないものは使わないこと。"""
import json
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.ai import providers, shared
from app.content.catalog import get_catalog
from app.main import create_app
from tests.test_infographic import AUTH, BODY, ITEM, MEMO, PNG, FakeCodex, _wait
from tools import export_shared_infographics as export

URL = "https://example.test/passpath"


def _client(tmp_path: Path, monkeypatch, fake, db: str, images: str):
    monkeypatch.setenv("BASIC_AUTH_PASSWORD", "pw")
    monkeypatch.setitem(providers.PROVIDERS, "codex", fake)
    from app.ai import service
    monkeypatch.setattr(service, "AI_IMAGES", tmp_path / images)
    return TestClient(create_app(tmp_path / db, get_catalog()), headers=AUTH)


@pytest.fixture
def published(tmp_path, monkeypatch):
    """利用者Aが図解を作り、書き出した公開先（ディレクトリ）を URL として読めるようにする。"""
    shared.reset()
    a = _client(tmp_path, monkeypatch, FakeCodex(), "a.db", "a_images")
    a.post("/api/ai/ask", json={**BODY, "thread": "t1"})
    assert json.loads(_wait(a, "t1")[-1]["text"])["image"]
    out = tmp_path / "public"
    items, files, skipped = export.collect(tmp_path / "a.db", tmp_path / "a_images", get_catalog(), set())
    export.write(out, items, files)
    requests = []

    def fake_get(url, limit):
        requests.append(url)
        assert url.startswith(URL + "/")
        return (out / url[len(URL) + 1:]).read_bytes()

    monkeypatch.setattr(shared, "_get", fake_get)
    monkeypatch.setenv("PASSPATH_SHARED_INFOGRAPHICS_URL", URL)
    yield out, requests
    shared.reset()


def test_export_writes_index_and_images(published):
    out, _ = published
    index = json.loads((out / "index.json").read_text(encoding="utf-8"))
    entry = index["items"][ITEM]["infographic"]
    assert index["format"] == shared.FORMAT and "人による確認をしていません" in index["notice"]
    assert entry["memo"]["answer"] == "ア" and entry["citation"].startswith("出典：")
    assert (out / entry["image"]).read_bytes() == PNG


def test_other_user_uses_published_infographic_without_generating(tmp_path, monkeypatch, published):
    fake = FakeCodex()
    b = _client(tmp_path, monkeypatch, fake, "b.db", "b_images")
    r = b.post("/api/ai/ask", json={**BODY, "thread": "t1"}).json()
    assert r["cached"] is True and fake.calls == 0 and fake.image_calls == 0  # 利用枠を使わない
    m = _wait(b, "t1")[-1]
    content = json.loads(m["text"])
    assert m["provider"] == "shared" and content["shared"]["unverified"] is True
    assert "AI が生成" in content["shared"]["notice"]
    assert b.get(f"/api/ai/images/{content['image']}").content == PNG
    # 2回目は手元に保存したものを出す（公開先の画像は取り直さない）
    _, requests = published
    n = len(requests)
    assert b.post("/api/ai/ask", json={**BODY, "thread": "t2"}).json()["cached"] is True
    assert len(requests) == n
    # 「作り直す」は自分で作る
    b.post("/api/ai/ask", json={**BODY, "thread": "t2", "force": True})
    assert json.loads(_wait(b, "t2")[-1]["text"]).get("shared") is None and fake.image_calls == 1


def test_answering_shows_published_infographic_with_cache_only(tmp_path, monkeypatch, published):
    # 回答後に「保存済みがあれば出す」依頼でも、公開図解が出る
    b = _client(tmp_path, monkeypatch, FakeCodex(), "b.db", "b_images")
    r = b.post("/api/ai/ask", json={**BODY, "thread": "t1", "cache_only": True}).json()
    assert r["cached"] is True and r["message_id"]


@pytest.mark.parametrize("tamper", ["image", "answer"])
def test_tampered_published_infographic_is_not_used(tmp_path, monkeypatch, published, tamper):
    out, _ = published
    index = json.loads((out / "index.json").read_text(encoding="utf-8"))
    entry = index["items"][ITEM]["infographic"]
    if tamper == "image":
        (out / entry["image"]).write_bytes(PNG + b"x")  # 目録の sha256 と合わない
    else:
        entry["memo"] = {**MEMO, "answer": "イ"}  # 公式の正答と食い違う
        (out / "index.json").write_text(json.dumps(index, ensure_ascii=False), encoding="utf-8")
    fake = FakeCodex()
    b = _client(tmp_path, monkeypatch, fake, "b.db", "b_images")
    assert b.post("/api/ai/ask", json={**BODY, "thread": "t1"}).json()["cached"] is False
    assert json.loads(_wait(b, "t1")[-1]["text"]).get("shared") is None and fake.image_calls == 1


def test_unreachable_source_falls_back_and_backs_off(tmp_path, monkeypatch):
    shared.reset()
    calls = []

    def down(url, limit):
        calls.append(url)
        raise OSError("届かない")

    monkeypatch.setattr(shared, "_get", down)
    monkeypatch.setenv("PASSPATH_SHARED_INFOGRAPHICS_URL", URL)
    fake = FakeCodex()
    b = _client(tmp_path, monkeypatch, fake, "b.db", "b_images")
    b.post("/api/ai/ask", json={**BODY, "thread": "t1"})
    assert json.loads(_wait(b, "t1")[-1]["text"])["image"] and fake.image_calls == 1
    b.post("/api/ai/ask", json={**BODY, "item_id": "ipa:2025r07h:st:am2:q05", "thread": "t2", "cache_only": True})
    assert len(calls) == 1  # しばらくは試さない
    shared.reset()


def test_withdrawn_infographic_is_not_exported(tmp_path, monkeypatch, published):
    out, _ = published
    withdrawn = tmp_path / "withdrawn.txt"
    withdrawn.write_text(f"{ITEM} infographic  # 誤りの報告\n", encoding="utf-8")
    items, files, skipped = export.collect(tmp_path / "a.db", tmp_path / "a_images", get_catalog(),
                                           export.read_withdrawn(withdrawn))
    export.write(out, items, files)
    assert ITEM not in json.loads((out / "index.json").read_text(encoding="utf-8"))["items"]
    assert not list((out / "images").glob("*.png")) and any("取り下げ" in s for s in skipped)


def test_not_used_when_url_is_not_set(tmp_path, monkeypatch):
    shared.reset()
    monkeypatch.delenv("PASSPATH_SHARED_INFOGRAPHICS_URL", raising=False)
    monkeypatch.setattr(shared, "_get", lambda *a: pytest.fail("公開先を読まない"))
    fake = FakeCodex()
    b = _client(tmp_path, monkeypatch, fake, "b.db", "b_images")
    b.post("/api/ai/ask", json={**BODY, "thread": "t1"})
    assert json.loads(_wait(b, "t1")[-1]["text"])["image"] and fake.image_calls == 1
