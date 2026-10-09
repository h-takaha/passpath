"""学習エンジンとAPIの主要フロー（一時DB・AI呼び出しなし）。"""
import base64
import json
from datetime import date, timedelta

import pytest
from fastapi.testclient import TestClient

from app.ai.service import _validate_suggestions
from app.content.catalog import get_catalog
from app.engine import planner
from app.engine.srs import LADDER, next_state
from app.engine.srs import today as srs_today
from app.main import create_app

AUTH = {"Authorization": "Basic " + base64.b64encode(b"admin:pw").decode()}


@pytest.fixture()
def client(tmp_path, monkeypatch):
    monkeypatch.setenv("BASIC_AUTH_PASSWORD", "pw")
    app = create_app(tmp_path / "t.db", get_catalog())
    c = TestClient(app, headers=AUTH)
    c.app_ref = app
    return c


def test_srs_ladder():
    d = date(2026, 10, 4)
    assert next_state(3, False, 3, d) == (0, d + timedelta(days=1))
    assert next_state(2, True, 1, d) == (2, d + timedelta(days=2))
    assert next_state(0, True, 3, d) == (2, d + timedelta(days=LADDER[1]))
    assert next_state(0, True, 2, d) == (1, d + timedelta(days=LADDER[0]))


def test_auth_fail_closed(tmp_path, monkeypatch):
    monkeypatch.delenv("BASIC_AUTH_PASSWORD", raising=False)
    app = create_app(tmp_path / "a.db", get_catalog())
    c = TestClient(app)
    assert c.get("/healthz").status_code == 200
    assert c.get("/api/home").status_code == 401
    assert c.get("/api/home", headers=AUTH).status_code == 401  # パスワード未設定なら認証情報があっても拒否


def test_plan_phase_and_reasons(client):
    cat = get_catalog()
    course = cat.courses["ipa-st"]
    assert planner.phase(course, date(2026, 10, 10)) == "A"
    assert planner.phase(course, date(2026, 11, 1)) == "B"
    plan = client.get("/api/courses/ipa-st/plan?minutes=15").json()
    mcq = plan["blocks"][0]
    assert mcq["kind"] == "mcq" and len(mcq["items"]) == 8
    assert all(i["reason"] for i in mcq["items"])


def test_answer_resume_review_cycle(client):
    sid = client.post("/api/courses/ipa-st/plan/start", json={"minutes": 5}).json()["session_id"]
    s = client.get(f"/api/sessions/{sid}").json()
    first = s["items"][0]
    assert "answer" not in first  # 回答前は正答を返さない
    item = get_catalog().item(first["id"])
    wrong = next(c for c in "アイウエ" if c != item["answer"])
    r = client.post(f"/api/sessions/{sid}/answer", json={"item_id": first["id"], "choice": wrong, "confidence": 3}).json()
    assert r["correct"] is False and r["answer"] == item["answer"]
    assert client.post(f"/api/attempts/{r['attempt_id']}/cause", json={"cause": "confusion"}).status_code == 200
    # 再読込しても回答と正答が残る（続きから再開できる）
    s2 = client.get(f"/api/sessions/{sid}").json()
    assert s2["items"][0]["response"]["choice"] == wrong and s2["items"][0]["answer"] == item["answer"]
    assert client.get("/api/home").json()["courses"][0]["resume"]["session_id"] == sid
    # 誤答は翌日の復習対象になる
    db = client.app_ref.state.db
    st = db.one("SELECT * FROM item_state WHERE item_id=?", (first["id"],))
    assert st["wrong"] == 1 and st["due_on"] == (srs_today() + timedelta(days=1)).isoformat()
    opts = client.get("/api/courses/ipa-st/practice/options").json()
    assert next(x for x in opts["statuses"] if x["id"] == "wrong")["count"] == 1


def test_mock_scoring(client):
    sid = client.post("/api/courses/ipa-st/mock", json={"subject": "A2", "source": "2025r07h"}).json()["session_id"]
    s = client.get(f"/api/sessions/{sid}").json()
    assert len(s["items"]) == 25 and s["time_limit_sec"] == 40 * 60
    cat = get_catalog()
    for it in s["items"][:20]:
        r = client.post(f"/api/sessions/{sid}/answer", json={"item_id": it["id"], "choice": cat.item(it["id"])["answer"]}).json()
        assert r == {"saved": True}  # 模試は採点まで正誤を出さない
    res = client.post(f"/api/sessions/{sid}/finish").json()["result"]
    assert res["correct"] == 20 and res["score"] == 80 and res["pass_score"] == 60


def test_short_mock_is_scaled(client):
    sid = client.post("/api/courses/ipa-st/mock", json={"subject": "A2", "short": True}).json()["session_id"]
    s = client.get(f"/api/sessions/{sid}").json()
    n = len(s["items"])
    cat = get_catalog()
    for it in s["items"]:
        client.post(f"/api/sessions/{sid}/answer", json={"item_id": it["id"], "choice": cat.item(it["id"])["answer"]})
    res = client.post(f"/api/sessions/{sid}/finish").json()["result"]
    assert res["correct"] == n and res["score"] == 100


def test_written_flow(client):
    iid = "ipa:2025r07h:st:pm1:q1"
    d = client.get(f"/api/courses/ipa-st/written/{iid}").json()
    assert d["draft"] is None and "answer" not in d["item"]["fields"][0]
    client.put(f"/api/courses/ipa-st/written/{iid}", json={"answers": {"1(1)": "テスト"}, "elapsed_sec": 30})
    client.post(f"/api/courses/ipa-st/written/{iid}/submit", json={"ai_feedback": False})
    d = client.get(f"/api/courses/ipa-st/written/{iid}").json()
    assert d["draft"]["submitted_at"] and d["item"]["fields"][0]["answer"]  # 提出後に公式解答例を開示
    assert client.post(f"/api/courses/ipa-st/written/{iid}/grade", json={"grades": {"1(1)": "good"}}).status_code == 200
    assert client.get(f"/api/img/{iid}/answer.png").headers["content-type"] == "image/png"


def test_essay_and_experience_flow(client):
    exp = client.post("/api/ext/st_experience", json={"title": "基幹刷新", "data": {"org_issue": "受注遅延"}}).json()
    eid = client.post("/api/courses/ipa-st/essays", json={"item_id": "ipa:2025r07h:st:pm2:q1"}).json()["essay_id"]
    client.put(f"/api/essays/{eid}", json={"stage": "write", "body": {"ア": "本文"}, "experience_ids": [exp["id"]]})
    client.post(f"/api/essays/{eid}/versions", json={"note": "v1"})
    e = client.get(f"/api/essays/{eid}").json()
    assert e["essay"]["body"]["ア"] == "本文" and e["essay"]["experience_ids"] == [exp["id"]]
    assert len(e["versions"]) == 1 and e["item"]["limits"]["ア"] == {"min": 400, "max": 800}


def test_suggestions_drop_unregistered_experiences():
    raw = json.dumps({"suggestions": [{"id": 1, "fit": "中"}, {"id": 99, "fit": "高"}, {"id": "#2", "fit": "高"}]})
    out = json.loads(_validate_suggestions(raw, {1, 2}))
    assert [s["id"] for s in out["suggestions"]] == [2, 1] and out["dropped_unknown"] == 1


def test_image_rendering(client):
    r = client.get("/api/img/ipa:2013h25a:st:am2:q12.png")  # /Rotate 付きの原本
    assert r.status_code == 200 and r.content[:4] == b"\x89PNG"
    assert client.get("/api/img/ipa:2025r07h:st:pm2:q1/page/0.png").status_code == 200


def test_static_files_are_revalidated(client):
    # deploy 後に古い JS を使い続けないよう、毎回確かめさせる（変わっていなければ 304）
    r = client.get("/static/js/ai.js")
    assert r.status_code == 200 and r.headers["cache-control"] == "no-cache"
    r2 = client.get("/static/js/ai.js", headers={"If-None-Match": r.headers["etag"]})
    assert r2.status_code == 304
