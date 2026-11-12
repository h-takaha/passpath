"""読者特典の原本保持・確認境界・認証・提出後開示（AIは呼ばない）。"""
import base64
import json
from pathlib import Path

import pymupdf
import pytest
from fastapi.testclient import TestClient

from app.content.catalog import get_catalog
from app.content.reader_materials import ReaderMaterials, index_hash
from app.main import create_app
from tools.ingest.reader_materials import import_folder, item_for_name, record_review

AUTH = {"Authorization": "Basic " + base64.b64encode(b"admin:pw").decode()}
B1 = "ipa:2022r04h:st:pm1:q2"
B2 = "ipa:2022r04h:st:pm2:q2"


@pytest.fixture()
def imported(tmp_path):
    source, root, review = (tmp_path / name for name in ("source", "materials", "review"))
    source.mkdir()
    for part in (1, 2):
        with pymupdf.open() as doc:
            page = doc.new_page()
            page.insert_text((40, 60), f"Example pm{part} question 2")
            doc.save(source / f"ST_R04_pm{part}_Q2_A_web.pdf")
    import_folder(source, root, review, get_catalog())
    return source, root, review


def test_mapping_and_private_review(imported):
    source, root, review = imported
    cat = get_catalog()
    assert item_for_name("ST_R01_pm1_Q1_A_webt.pdf", cat)["id"] == "ipa:2019r01a:st:pm1:q1"
    assert item_for_name("ST_H22_pm2_Q1_A_web.pdf", cat)["id"] == "ipa:2010h22a:st:pm2:q1"
    with pytest.raises(ValueError):
        item_for_name("ST_R02_pm1_Q1_A_web.pdf", cat)
    assert not ReaderMaterials(root).info("ipa-st", B1)  # 目視確認前は出さない
    record_review(root, review / "candidate.json")
    store = ReaderMaterials(root)
    assert len(store.documents) == 2
    entry = store.documents[B1]
    assert store.path(B1).read_bytes() == (source / entry["original_name"]).read_bytes()
    before = (root / "index.json").read_bytes()
    import_folder(source, root, review, cat)
    assert (root / "index.json").read_bytes() == before  # 再取込みは同一
    (source / entry["original_name"]).write_bytes(b"changed")
    with pytest.raises(ValueError, match="上書きしません"):
        import_folder(source, root, review, cat)
    # ファイルまたは対応の変化を確認済みとして扱わない
    store.path(B1).write_bytes(b"damaged")
    assert store.info("ipa-st", B1) is None
    with pytest.raises(ValueError, match="ハッシュ"):
        record_review(root, review / "candidate.json")


def test_changed_index_and_invalid_path_fail_closed(imported):
    _, root, review = imported
    record_review(root, review / "candidate.json")
    path = root / "index.json"
    index = json.loads(path.read_text("utf-8"))
    index["documents"][B1]["pages"] += 1
    path.write_text(json.dumps(index), "utf-8")
    assert not ReaderMaterials(root).documents
    with pytest.raises(ValueError, match="索引"):
        record_review(root, review / "candidate.json")
    index["documents"][B1]["file"] = "../../outside.pdf"
    index["review"]["index_sha256"] = index_hash(index["documents"])
    path.write_text(json.dumps(index), "utf-8")
    assert not ReaderMaterials(root).documents


def test_authenticated_disclosure_and_retry(imported, tmp_path, monkeypatch):
    _, root, review = imported
    record_review(root, review / "candidate.json")
    monkeypatch.setenv("BASIC_AUTH_PASSWORD", "pw")
    monkeypatch.setenv("STUDY_READER_MATERIALS", str(root))
    app = create_app(tmp_path / "dev.db", get_catalog())
    client = TestClient(app, headers=AUTH)
    written = f"/api/courses/ipa-st/written/{B1}"
    base = f"/api/courses/ipa-st/reader-materials/{B1}"
    essay_base = f"/api/courses/ipa-st/reader-materials/{B2}"
    for suffix in ("/pdf", "/pages/1"):
        assert TestClient(app).get(base + suffix).status_code == 401
        assert TestClient(app).get(essay_base + suffix).status_code == 401
        assert client.get(base + suffix).status_code == 403
    assert client.get(written).json()["item"]["reader_material"] is None
    assert sum(i["has_reader_material"] for i in client.get("/api/courses/ipa-st/written").json()["items"]) == 1
    client.put(written, json={"answers": {"1": "my answer"}}).raise_for_status()
    assert client.get(base + "/pdf").status_code == 403
    client.post(written + "/submit", json={"ai_feedback": False}).raise_for_status()
    material = client.get(written).json()["item"]["reader_material"]
    assert material["provenance"] == "publisher"
    pdf = client.get(material["pdf_url"])
    assert pdf.status_code == 200 and pdf.content.startswith(b"%PDF")
    assert pdf.headers["cache-control"] == "private, no-store"
    assert pdf.headers["x-content-type-options"] == "nosniff"
    assert client.get(base + "/pages/1").content.startswith(b"\x89PNG")
    for page in (0, -1, 2):
        assert client.get(base + f"/pages/{page}").status_code == 404
    client.post(written + "/retry").raise_for_status()
    assert client.get(base + "/pdf").status_code == 403
    assert client.get(written).json()["item"]["reader_material"] is None
    assert client.get(essay_base + "/pdf").status_code == 200
    eid = client.post("/api/courses/ipa-st/essays", json={"item_id": B2}).json()["essay_id"]
    essay = client.get(f"/api/essays/{eid}").json()
    assert essay["item"]["reader_material"]["pages"] == 1
    assert essay["essay"]["body"] == {} and essay["essay"]["stage"] == "theme"
    assert sum(i["has_reader_material"] for i in client.get("/api/courses/ipa-st/essays").json()["items"]) == 1
    assert client.get(essay_base.replace("ipa-st/reader", "missing/reader") + "/pdf").status_code == 404
    # 既存のコースでも、そのプールに属さない問題は開けない。
    from dataclasses import replace
    course = app.state.catalog.courses["ipa-st"]
    monkeypatch.setitem(app.state.catalog.courses, "other", replace(course, id="other", subjects=course.subjects[:2]))
    assert client.get(essay_base.replace("ipa-st/reader", "other/reader") + "/pdf").status_code == 404
    # 保管場所やローカルのファイル名はAPIへ出さない。
    assert str(root) not in json.dumps(material)
    assert client.get("/var/reader_materials/index.json").headers.get("content-type", "").startswith("text/html")


def test_missing_and_corrupt_optional_index(tmp_path, monkeypatch):
    monkeypatch.setenv("BASIC_AUTH_PASSWORD", "pw")
    monkeypatch.setenv("STUDY_READER_MATERIALS", str(tmp_path / "absent"))
    app = create_app(tmp_path / "dev.db", get_catalog())
    client = TestClient(app, headers=AUTH)
    assert not any(i["has_reader_material"] for i in client.get("/api/courses/ipa-st/essays").json()["items"])
    assert client.get(f"/api/courses/ipa-st/reader-materials/{B2}/pdf").status_code == 404
    root = tmp_path / "absent"
    root.mkdir()
    (root / "index.json").write_text("broken", "utf-8")
    assert ReaderMaterials(root).issues


def test_model_answers_pick_essay_pages(tmp_path, monkeypatch):
    """B-2の模範解答: 原稿用紙の目盛りのあるページだけを論文例とし、一覧APIで返す。"""
    source, root, review = (tmp_path / name for name in ("source", "materials", "review"))
    source.mkdir()
    with pymupdf.open() as doc:
        for text in ("Commentary", "Design sheet", "5 10 15 20 25 30 Chapter 1", "5 10 15 20 25 Chapter 2"):
            doc.new_page().insert_text((40, 60), text)
        doc.save(source / "ST_R04_pm2_Q2_A_web.pdf")
    import_folder(source, root, review, get_catalog())
    record_review(root, review / "candidate.json")
    assert ReaderMaterials(root).answer_pages(B2) == [3, 4]
    monkeypatch.setenv("BASIC_AUTH_PASSWORD", "pw")
    monkeypatch.setenv("STUDY_READER_MATERIALS", str(root))
    client = TestClient(create_app(tmp_path / "dev.db", get_catalog()))
    assert client.get("/api/courses/ipa-st/essays/model-answers").status_code == 401
    data = client.get("/api/courses/ipa-st/essays/model-answers", headers=AUTH).json()
    assert [i["id"] for i in data["items"]] == [B2]
    item = data["items"][0]
    assert item["material"]["answer_pages"] == [3, 4] and item["material"]["provenance"] == "publisher"
    assert set(item["setsumon_images"]) == {"ア", "イ", "ウ"}
    assert item["intent"] and item["comment"] and item["comment_source"]["url"]  # IPA公式の出題趣旨・採点講評も並べる
    assert client.get(item["material"]["page_url"] + "3", headers=AUTH).headers["content-type"] == "image/png"
