"""一括生成の除外・中断再開・不明な送信の再送防止（外部AIなし）。"""
import json
import sys

import httpx
import pytest

from app.content.catalog import Catalog
from app.db import Database
from tools import generate_infographics as batch


def test_candidates_skip_existing_diagrams_and_answered_items(tmp_path):
    cat = Catalog()
    items = cat.subject_items(cat.courses["ipa-st"], "A2")
    db = Database(tmp_path / "db.sqlite")
    images = tmp_path / "images"
    images.mkdir()
    name = "a" * 24 + ".png"
    (images / name).write_bytes(b"\x89PNG\r\n\x1a\n")
    with db.tx() as conn:
        conn.execute("INSERT INTO ai_cache(item_id,key,version,content,provider,model,created_at) "
                     "VALUES (?,'infographic_elementary:image','old',?,'codex','test','2000-01-01')",
                     (items[0]["id"], json.dumps({"image": name})))
        conn.execute("INSERT INTO item_state(course,item_id,subject,attempts) VALUES ('ipa-st',?,'A2',1)",
                     (items[1]["id"],))
    ready, answered = batch.snapshot(tmp_path / "db.sqlite", images, "ipa-st")
    picks = batch.candidates(cat, "ipa-st", ready, answered)
    assert len(picks) == 878 and len(set(picks)) == len(picks)
    assert items[0]["id"] not in picks and items[1]["id"] not in picks
    assert picks[:2] == [items[2]["id"], items[3]["id"]]


def test_candidates_limit_to_subjects():
    # 科目A-1を免除する受験者向けに、A-2だけを対象にできる
    cat = Catalog()
    a2 = {i["id"] for i in cat.subject_items(cat.courses["ipa-sc"], "A2")}
    picks = batch.candidates(cat, "ipa-sc", set(), set(), ["A2"])
    assert set(picks) == a2 and len(picks) == 475


@pytest.mark.parametrize("pending", [True, False])
def test_resume_waits_same_message_and_never_resends_unknown_post(tmp_path, monkeypatch, pending):
    db_path = tmp_path / "db.sqlite"
    Database(db_path)
    images = tmp_path / "images"
    images.mkdir()
    name = "a" * 24 + ".png"
    (images / name).write_bytes(b"\x89PNG\r\n\x1a\n")
    iid = "ipa:2025r07h:st:am2:q01"
    report = tmp_path / "report.json"
    report.write_text(json.dumps({"url": "http://test", "course": "ipa-st", "items": [iid],
                                  "completed": [], "skipped": [], "status": "stopped"}), "utf-8")
    env = tmp_path / ".env"
    env.write_text("BASIC_AUTH_PASSWORD=test", "utf-8")
    requests = []
    def handler(request):
        requests.append(request.method)
        if request.method == "POST":
            raise httpx.ReadTimeout("送信結果不明", request=request)
        status = "pending" if len(requests) == 1 else "done"
        msgs = [{"id": 7, "role": "assistant", "quick": "infographic", "status": status,
                 "text": json.dumps({"image": name})}] if pending else []
        return httpx.Response(200, json={"messages": msgs})
    client_class = httpx.Client
    monkeypatch.setattr(batch.httpx, "Client", lambda **kwargs: client_class(
        transport=httpx.MockTransport(handler), **kwargs))
    monkeypatch.setattr(batch.time, "sleep", lambda _: None)
    monkeypatch.setattr(sys, "argv", ["batch", "--db", str(db_path), "--images", str(images),
                                      "--url", "http://test", "--env-file", str(env),
                                      "--report", str(report), "--resume", "--run"])
    if pending:
        batch.main()
        result = json.loads(report.read_text("utf-8"))
        assert result["status"] == "done" and result["completed"] == [iid]
        assert requests == ["GET", "GET"]
    else:
        with pytest.raises(httpx.ReadTimeout):
            batch.main()
        assert requests == ["GET", "POST"]
        assert json.loads(report.read_text("utf-8"))["status"] == "stopped"


def test_candidates_include_written_subject_even_after_submission():
    # 記述式の図解は答案に依らないので、提出済み（answered）でも対象にする
    cat = Catalog()
    b = [i["id"] for i in cat.subject_items(cat.courses["ipa-sc"], "B")]
    picks = batch.candidates(cat, "ipa-sc", {b[0]}, {b[1]}, ["B"])
    assert len(picks) == len(b) - 1 and b[0] not in picks and b[1] in picks
    assert batch.candidates(cat, "ipa-sc", set(), set()) == batch.candidates(cat, "ipa-sc", set(), set(), ["A1", "A2"])
