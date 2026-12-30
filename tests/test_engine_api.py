"""学習エンジンとAPIの主要フロー（一時DB・AI呼び出しなし）。"""
import base64
import json
from datetime import date, timedelta

import pytest
from fastapi.testclient import TestClient

from app.ai.service import _validate_suggestions
from app.ai import saved_images
from app.content.catalog import get_catalog
from app.engine import planner
from app.engine import study
from app.engine.srs import LADDER, next_state
from app.engine.srs import today as srs_today
from app.main import create_app

AUTH = {"Authorization": "Basic " + base64.b64encode(b"admin:pw").decode()}


@pytest.fixture()
def client(tmp_path, monkeypatch):
    monkeypatch.setenv("BASIC_AUTH_PASSWORD", "pw")
    app = create_app(tmp_path / "t.db", get_catalog())
    monkeypatch.setattr(saved_images, "AI_IMAGES", tmp_path / "images")
    saved_images.AI_IMAGES.mkdir()
    name = "a" * 24 + ".png"
    (saved_images.AI_IMAGES / name).write_bytes(b"\x89PNG\r\n\x1a\n")
    with app.state.db.tx() as conn:
        conn.executemany("INSERT INTO ai_cache(item_id,key,version,content,provider,model,created_at) "
                         "VALUES (?,'infographic:image','old',?,'codex','test','2000-01-01')",
                         [(i["id"], json.dumps({"image": name})) for i in get_catalog().items.values()
                          if i["format"] == "mcq4"])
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


@pytest.mark.parametrize("on,phase,count,has_b_task", [
    (date(2026, 10, 27), "A", 8, False),  # 科目A群の最終日までは四択だけ
    (date(2026, 10, 28), "B", 5, True),   # 翌日からは四択を減らし、記述・論述の課題を足す
])
def test_plan_phase_and_reasons(client, monkeypatch, on, phase, count, has_b_task):
    # 出題は試験期間で変わるので、実行した日に左右されないよう「今日」を固定する
    monkeypatch.setattr(planner, "today", lambda: on)
    assert planner.phase(get_catalog().courses["ipa-st"], on) == phase
    plan = client.get("/api/courses/ipa-st/plan?minutes=15").json()
    mcq = plan["blocks"][0]
    assert plan["phase"] == phase
    assert mcq["kind"] == "mcq" and len(mcq["items"]) == count
    assert all(i["reason"] for i in mcq["items"])
    assert any(b["kind"] != "mcq" for b in plan["blocks"]) is has_b_task


def mark_answered(db, items, due_on="2000-01-02"):
    with db.tx() as conn:
        conn.executemany(
            "INSERT INTO item_state(course,item_id,subject,attempts,wrong,last_correct,last_at,due_on,retry) "
            "VALUES ('ipa-st',?,'A2',1,1,0,'2000-01-01T12:00:00+09:00',?,1)",
            [(it["id"], due_on) for it in items],
        )


@pytest.mark.parametrize("minutes", [5, 15, 30, 60])
def test_today_prefers_unanswered_over_due_retry_and_weak(client, minutes):
    cat = get_catalog()
    course = cat.courses["ipa-st"]
    db = client.app_ref.state.db
    answered = cat.subject_items(course, "A2")[:40]
    mark_answered(db, answered)
    answered_ids = {i["id"] for i in answered}
    plan = client.get(f"/api/courses/ipa-st/plan?minutes={minutes}").json()
    block = next(b for b in plan["blocks"] if b["kind"] == "mcq")
    picks = [i["item_id"] for i in block["items"]]
    assert len(picks) == len(set(picks))
    assert not answered_ids.intersection(picks)
    assert all(i["reason"].startswith("未回答:") for i in block["items"])
    sid = client.post("/api/courses/ipa-st/plan/start", json={"minutes": minutes}).json()["session_id"]
    assert study.get_session(db, sid)["items"] == picks
    # 復習を明示的に選ぶ演習は引き続き利用できる。
    opts = client.get("/api/courses/ipa-st/practice/options?subject=A2").json()
    assert next(s for s in opts["statuses"] if s["id"] == "due")["count"] == len(answered)


def test_today_reduces_count_instead_of_filling_with_reviews(client):
    cat = get_catalog()
    course = cat.courses["ipa-st"]
    db = client.app_ref.state.db
    items = cat.subject_items(course, "A2")
    mark_answered(db, items[2:])
    # フラグだけ付けた問題も未回答として扱う。
    study.set_flag(db, course.id, "A2", items[0]["id"], "retry", True)
    before = study.item_states(db, course.id)
    picks = planner.select_mcq(db, cat, course, 8, ["A2"])
    assert [iid for iid, _ in picks[:2]] == [i["id"] for i in items[:2]]
    assert all(reason.startswith("未回答:") for _, reason in picks[:2])
    assert len(picks) == len({iid for iid, _ in picks}) == 2
    assert study.item_states(db, course.id) == before


def test_unanswered_pass_visits_every_item_once(client):
    cat = get_catalog()
    course = cat.courses["ipa-st"]
    db = client.app_ref.state.db
    study.set_setting(db, course.id, "a1_exempt", True)
    subjects = planner.mcq_subjects(db, course)
    assert subjects == ["A2"]
    items = cat.subject_items(course, "A2")
    visited = []
    while len(visited) < len(items):
        picks = planner.select_mcq(db, cat, course, 25, subjects)
        assert not set(visited).intersection(iid for iid, _ in picks)
        assert all(reason.startswith("未回答:") for _, reason in picks)
        visited.extend(iid for iid, _ in picks)
        mark_answered(db, [cat.item(iid) for iid, _ in picks])
    assert visited == [i["id"] for i in items]
    assert planner.select_mcq(db, cat, course, 25, subjects) == []


def test_today_does_not_select_answered_retry_or_stale(client):
    cat = get_catalog()
    course = cat.courses["ipa-st"]
    db = client.app_ref.state.db
    items = cat.subject_items(course, "A2")
    mark_answered(db, items, due_on="2099-01-01")
    with db.tx() as conn:
        conn.execute("UPDATE item_state SET retry=0 WHERE course='ipa-st'")
        conn.execute("UPDATE item_state SET retry=1 WHERE item_id=?", (items[0]["id"],))
    picks = planner.select_mcq(db, cat, course, 8, ["A2"])
    assert picks == []


def test_today_requires_real_diagram_and_accepts_elementary_and_old_versions(client):
    db = client.app_ref.state.db
    cat = get_catalog()
    course = cat.courses["ipa-st"]
    items = cat.subject_items(course, "A2")[:6]
    with db.tx() as conn:
        conn.execute("DELETE FROM ai_cache")
        for i, content, key in [
            (items[0], {"image": None, "memo": {}}, "infographic:image"),
            (items[1], {"image": "b" * 24 + ".png"}, "infographic:image"),
            (items[2], {"image": "../study.db"}, "infographic:image"),
            (items[3], {"image": "a" * 24 + ".png"}, "infographic:memo"),
            (items[4], {"image": "a" * 24 + ".png"}, "infographic_elementary:image"),
            (items[5], {"image": "a" * 24 + ".png"}, "infographic:image"),
        ]:
            conn.execute("INSERT INTO ai_cache(item_id,key,version,content,provider,model,created_at) "
                         "VALUES (?,?,'old',?,'codex','test','2000-01-01')", (i["id"], key, json.dumps(content)))
    study.set_flag(db, course.id, "A2", items[4]["id"], "retry", True)
    picks = planner.select_mcq(db, cat, course, 8, ["A2"])
    assert [iid for iid, _ in picks] == [items[4]["id"], items[5]["id"]]
    assert all("図解生成済み" in reason for _, reason in picks)
    sid = client.post("/api/courses/ipa-st/plan/start", json={"minutes": 15}).json()["session_id"]
    before = study.get_session(db, sid)
    # 保存済みをあとで消しても、開始済みセッションの問題列は変更しない。
    with db.tx() as conn:
        conn.execute("DELETE FROM ai_cache")
    assert study.get_session(db, sid) == before
    r = client.post("/api/courses/ipa-st/plan/start", json={"minutes": 15})
    assert r.status_code == 400 and "図解生成済み" in r.json()["detail"]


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


def test_setsumon_images_for_answer_fields(client):
    """記述・論述の回答欄に並べる設問: 設問ごとの原本の切り抜きを返す。"""
    from urllib.parse import quote
    iid = "ipa:2025r07h:st:pm1:q1"
    item = client.get(f"/api/courses/ipa-st/written/{iid}").json()["item"]
    assert list(item["setsumon_images"]) == ["1", "2", "3"] == list(dict.fromkeys(f["setsumon"] for f in item["fields"]))
    if not any(get_catalog().sources_dir.glob("*.pdf")):
        pytest.skip("原本PDFが未取得")
    assert client.get(item["setsumon_images"]["2"]).headers["content-type"] == "image/png"
    assert client.get(f"/api/img/{iid}/setsumon/9.png").status_code == 404
    eid = client.post("/api/courses/ipa-st/essays", json={"item_id": "ipa:2025r07h:st:pm2:q1"}).json()["essay_id"]
    essay_item = client.get(f"/api/essays/{eid}").json()["item"]
    assert list(essay_item["setsumon_images"]) == ["ア", "イ", "ウ"]
    assert essay_item["setsumon_images"]["ア"].endswith(f"/setsumon/{quote('ア')}.png")
    assert client.get(essay_item["setsumon_images"]["ア"]).headers["content-type"] == "image/png"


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
