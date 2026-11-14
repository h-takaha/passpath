"""生成プール（AI生成・確認済みの問題）と mcqx 形式: 教材の検査・採点・今日の学習・模試。

見本の生成問題は未確認（verified: false）なので、出題の流れは一時コピーで確認済みにして試す。
"""
import base64
import json
import shutil
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.content.catalog import Catalog, normalize_choice
from app.main import create_app

ROOT = Path(__file__).resolve().parents[1]
AUTH = {"Authorization": "Basic " + base64.b64encode(b"admin:pw").decode()}
POOL = "content/pools/aws-saa-gen/2026g00.json"


def _copy(tmp_path, edit=None) -> Path:
    shutil.copytree(ROOT / "content", tmp_path / "content")
    f = tmp_path / POOL
    d = json.loads(f.read_text("utf-8"))
    if edit:
        edit(d)
    f.write_text(json.dumps(d, ensure_ascii=False), "utf-8")
    return tmp_path / "content"


def _verify_all(d):
    from app.content.generated import review_hash
    for it in d["items"]:
        it["verified"] = True
        it["review"] = {"sha256": review_hash(it), "at": "2026-11-14T00:00:00+09:00", "checks": ["test"]}


def test_changed_after_review_is_not_served(tmp_path):
    """確認した後に中身が変わった生成問題は未確認として扱い、出題しない。"""
    def edit(d):
        _verify_all(d)
        d["items"][0]["stem"] += "（変更）"
    cat = Catalog(_copy(tmp_path, edit), ROOT / "var" / "sources")
    items = {i["id"]: i for i in cat.pools["aws-saa-gen"]}
    assert not items["gen:aws-saa:2026g00:q01"]["verified"] and items["gen:aws-saa:2026g00:q01"]["issues"]
    assert items["gen:aws-saa:2026g00:q02"]["verified"]


@pytest.fixture()
def client(tmp_path, monkeypatch):
    monkeypatch.setenv("BASIC_AUTH_PASSWORD", "pw")
    cat = Catalog(_copy(tmp_path, _verify_all), ROOT / "var" / "sources")
    c = TestClient(create_app(tmp_path / "t.db", cat), headers=AUTH)
    c.cat = cat
    return c


def test_generated_pool_in_repo_is_well_formed_and_not_served():
    cat = Catalog()
    items = cat.pools["aws-saa-gen"]
    assert items and all(i["provenance"] == "ai_generated" and i["format"] == "mcqx" for i in items)
    for i in items:
        assert i["sources"] and all(s["url"].startswith("https://docs.aws.amazon.com/") for s in i["sources"])
        assert i["field_provenance"] == "generated" and i["field"] == i["task"]
        assert {r["key"] for r in i["rationale"]} == {c["key"] for c in i["choices"]}
        assert {r["key"] for r in i["rationale"] if r["correct"]} == set(i["answer"].split(","))
        assert not i["verified"]  # 手書きの見本は照合・目視確認を経ていない
    assert cat.subject_items(cat.courses["aws-saa"], "SAA") == []
    # 公式のプールに生成問題は無い
    assert all(i["provenance"] == "official" for p, its in cat.pools.items() if p != "aws-saa-gen" for i in its)


@pytest.mark.parametrize("edit, msg", [
    (lambda d: d["items"][0].update(sources=[]), "根拠URL"),
    (lambda d: d["items"][0].update(answer=["Z"]), "正答"),
    (lambda d: d["items"][2].update(select=1), "正答"),
    (lambda d: d["items"][0].update(task="9.9"), "分野体系"),
    (lambda d: d["items"][0].update(verified=True), "review"),
    (lambda d: d.pop("provenance"), "生成プール"),
])
def test_generated_pool_rejects_bad_items(tmp_path, edit, msg):
    with pytest.raises(ValueError, match=msg):
        Catalog(_copy(tmp_path, edit), ROOT / "var" / "sources")


def test_normalize_choice():
    x = {"format": "mcqx", "choices": [{"key": k} for k in "ABCDE"]}
    assert normalize_choice(x, "D,B") == normalize_choice(x, ["B", "D"]) == "B,D"
    assert normalize_choice(x, ["B", "B", "D"]) == "B,D"
    assert normalize_choice(x, "F") is None and normalize_choice(x, []) is None
    assert normalize_choice({"format": "mcq4"}, "ア") == "ア"
    assert normalize_choice({"format": "mcq4"}, "A") is None


def _session(client, ids):
    from app.engine import study
    return study.create_session(client.app.state.db, course="aws-saa", mode="practice", title="t", items=ids, config={})


def test_multi_answer_scoring(client):
    sid = _session(client, ["gen:aws-saa:2026g00:q03", "gen:aws-saa:2026g00:q01"])
    s = client.get(f"/api/sessions/{sid}").json()
    it = s["items"][0]
    assert it["select"] == 2 and it["choices"] == list("ABCDE") and "answer" not in it and "rationale" not in it
    assert it["provenance"] == "ai_generated"
    # 部分一致は不正解。順序が違っても同じ回答として扱う
    r = client.post(f"/api/sessions/{sid}/answer", json={"item_id": it["id"], "choice": ["A", "D"]}).json()
    assert r["correct"] is False and r["answer"] == "A,C"
    sid2 = _session(client, ["gen:aws-saa:2026g00:q03"])
    r = client.post(f"/api/sessions/{sid2}/answer", json={"item_id": it["id"], "choice": "C,A"}).json()
    assert r["correct"] is True
    row = client.app.state.db.one("SELECT choice FROM attempts WHERE session_id=?", (sid2,))
    assert row["choice"] == "A,C"
    # 不正な選択肢は受け付けない
    assert client.post(f"/api/sessions/{sid}/answer", json={"item_id": s["items"][1]["id"], "choice": "ア"}).status_code == 400
    # 回答後は選択肢ごとの判断と根拠を出す
    shown = client.get(f"/api/courses/aws-saa/items/{it['id']}?reveal=true").json()
    assert shown["answer"] == "A,C" and shown["sources"] and len(shown["rationale"]) == 5


def test_today_plan_without_infographics(client):
    plan = client.get("/api/courses/aws-saa/plan?minutes=15").json()
    assert plan["require_infographic"] is False
    assert [b["kind"] for b in plan["blocks"]] == ["mcq"] and len(plan["blocks"][0]["items"]) == 3
    assert "図解" not in plan["focus"]
    sid = client.post("/api/courses/aws-saa/plan/start", json={"minutes": 15}).json()["session_id"]
    assert len(client.get(f"/api/sessions/{sid}").json()["items"]) == 3


def test_mock_with_small_pool_has_no_pass_judgement(client):
    sid = client.post("/api/courses/aws-saa/mock", json={"subject": "SAA"}).json()["session_id"]
    s = client.get(f"/api/sessions/{sid}").json()
    assert len(s["items"]) == 3 and s["time_limit_sec"] == round(130 * 3 / 65) * 60
    for it in s["items"]:
        client.post(f"/api/sessions/{sid}/answer", json={"item_id": it["id"], "choice": {
            "gen:aws-saa:2026g00:q01": "D", "gen:aws-saa:2026g00:q02": "A", "gen:aws-saa:2026g00:q03": ["C", "A"]}[it["id"]]})
    r = client.post(f"/api/sessions/{sid}/finish").json()["result"]
    assert r["correct"] == 3 and r["score"] == 100.0 and r["pass_score"] is None
    assert "合否の目安は出しません" in r["note"]


def test_ai_context_for_generated_item(client):
    from app.ai.prompts import build_context
    cat = client.cat
    text, images = build_context("mcq", cat, cat.courses["aws-saa"], cat.items["gen:aws-saa:2026g00:q03"],
                                 client.app.state.db, personal=False)
    assert images == [] and "AI生成・確認済み" in text and "IPA" not in text and "2つ選ぶ" in text
    r = client.post("/api/ai/ask", json={"course": "aws-saa", "item_id": "gen:aws-saa:2026g00:q03", "kind": "mcq",
                                         "quick": "infographic"})
    assert r.status_code == 400
