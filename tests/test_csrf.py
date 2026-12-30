"""書き込みは、別サイトのページから送らされたものを断る。"""
import pytest
from fastapi.testclient import TestClient

from app.content.catalog import get_catalog
from app.engine import study
from app.main import create_app

AUTH = ("admin", "pw")
FORM = {"Content-Type": "application/x-www-form-urlencoded"}


@pytest.fixture()
def app(tmp_path, monkeypatch):
    monkeypatch.setenv("BASIC_AUTH_PASSWORD", AUTH[1])
    monkeypatch.delenv("BASIC_AUTH_USER", raising=False)
    return create_app(tmp_path / "t.db", get_catalog())


@pytest.mark.parametrize("headers,refused", [
    ({"Origin": "https://evil.example"}, True),
    ({"Origin": "https://evil.example", "Sec-Fetch-Site": "cross-site"}, True),
    ({"Origin": "null"}, True),
    ({"Origin": "http://testserver", "Sec-Fetch-Site": "same-origin"}, False),
    ({"Origin": "https://pc.example.ts.net", "X-Forwarded-Host": "pc.example.ts.net"}, False),  # Tailscale Serve 経由
    ({}, False),  # ブラウザ以外（スクリプト）
])
def test_only_own_page_can_finish_and_retry(app, headers, refused):
    client, db = TestClient(app), app.state.db
    sid = study.create_session(db, course="ipa-st", mode="practice", title="t", items=[], config={})
    item = next(i for i in app.state.catalog.items.values() if i["pool"] == "ipa-st-pm1")
    status = 403 if refused else 200
    headers = {**FORM, **headers}
    assert client.post(f"/api/sessions/{sid}/finish", auth=AUTH, headers=headers).status_code == status
    assert client.post(f"/api/courses/ipa-st/written/{item['id']}/retry", auth=AUTH, headers=headers).status_code == status
    assert bool(study.get_session(db, sid)["finished_at"]) is not refused
    assert len(db.q("SELECT id FROM written_answers")) == (0 if refused else 1)


def test_reading_and_authentication_are_unchanged(app):
    client = TestClient(app)
    assert client.get("/healthz", headers={"Sec-Fetch-Site": "cross-site"}).status_code == 200
    assert client.post("/api/sessions/1/finish").status_code == 401
