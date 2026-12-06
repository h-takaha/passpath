"""教材の整合性: 公式問題の取込結果が検証ルールを満たしていること。"""
import hashlib
import json
from pathlib import Path

import pytest
import yaml

from app.content.catalog import Catalog

ROOT = Path(__file__).resolve().parents[1]
POOLS = ROOT / "content" / "pools"
KOUDO = ("sa", "pm", "nw", "es", "sm", "au", "db")
EXPECTED = {"ipa-st-am2": 25, "ipa-koudo-am1": 30, "ipa-sc-am2": 25, "ipa-ap-am": 80,
            **{f"ipa-{k}-am2": 25 for k in KOUDO}}
# 回数: ST は H21〜R7（R2はST未実施）。SC・AP は H28〜R7 の春秋（R2は春中止・10月実施）。
# 高度は年1回の H28〜R7。春期の区分（SA・NW・SM）は R2 が中止で9回、秋期・10月実施の区分は10回
EXAMS = {"ipa-st-am2": 16, "ipa-koudo-am1": 16, "ipa-sc-am2": 19, "ipa-ap-am": 19,
         "ipa-sa-am2": 9, "ipa-nw-am2": 9, "ipa-sm-am2": 9,
         "ipa-pm-am2": 10, "ipa-es-am2": 10, "ipa-au-am2": 10, "ipa-db-am2": 10}
# 記述のプール: (回数, 1回の問数)。SC の午後Ⅰ・Ⅱは R5春まで、午後は R5秋から。ES の午後Ⅱは R4秋まで記述
WRITTEN = {"ipa-st-pm1": (16, (3, 4)), "ipa-sc-pm1": (14, (3, 3)), "ipa-sc-pm2": (14, (2, 2)), "ipa-sc-pm": (5, (4, 4)),
           "ipa-ap-pm": (19, (11, 11)),
           "ipa-sa-pm1": (9, (3, 4)), "ipa-pm-pm1": (10, (3, 3)), "ipa-nw-pm1": (9, (3, 3)), "ipa-es-pm1": (10, (2, 3)),
           "ipa-sm-pm1": (9, (3, 3)), "ipa-au-pm1": (10, (3, 3)), "ipa-db-pm1": (10, (3, 3)),
           "ipa-nw-pm2": (9, (2, 2)), "ipa-db-pm2": (10, (2, 2)), "ipa-es-pm2": (7, (2, 2))}
# 論述のプール: (回数, 1回の問数)
ESSAY = {"ipa-st-pm2": (16, (2, 3)), "ipa-sa-pm2": (9, (2, 3)), "ipa-pm-pm2": (10, (2, 2)), "ipa-sm-pm2": (9, (2, 2)),
         "ipa-au-pm2": (10, (2, 2)), "ipa-es-pm2-essay": (3, (3, 3))}
SETSUMON_POOLS = (*WRITTEN, *ESSAY)
# IPAが「問題として成立しない」と注記し正解の無い問（出題しない）
NO_ANSWER = {"ipa:2016h28h:pm:am2:q02"}


def pool_files(pool):
    return [p for p in sorted((POOLS / pool).glob("*.json")) if p.name != "fields.json"]


@pytest.mark.parametrize("pool,count", EXPECTED.items())
def test_mcq_pools_complete_and_verified(pool, count):
    files = pool_files(pool)
    assert len(files) == EXAMS[pool]
    for f in files:
        d = json.loads(f.read_text("utf-8"))
        assert [i["no"] for i in d["items"]] == list(range(1, count + 1)), f.name
        for it in d["items"]:
            assert it["regions"] and all(r["rect"][3] - r["rect"][1] > 12 for r in it["regions"])
            if it["id"] in NO_ANSWER:
                assert it["answer"] is None and not it["verified"] and any("出題しない" in m for m in it["issues"])
                continue
            assert it["answer"] in "アイウエ" and len(it["answer"]) == 1
            assert it["verified"], (it["id"], it["issues"])
        assert d["segmentation_review"], f"{f.name}: 切り抜き範囲の目視確認記録とハッシュが一致しない"


def test_review_hashes_bind_regions():
    """目視確認の記録は切り抜き範囲のハッシュに結び付いている（範囲が変われば確認済みが外れる）。"""
    from tools.ingest.mcq import regions_hash
    review = yaml.safe_load((ROOT / "content/sources/overrides/segmentation_review.yaml").read_text("utf-8"))
    for pool in EXPECTED:
        for f in pool_files(pool):
            d = json.loads(f.read_text("utf-8"))
            assert review["regions_sha256"][f"{d['exam']}_{d['part']}"] == regions_hash(d["items"])


def test_written_and_essay_pools():
    for pool, (n_exams, (lo, hi)) in WRITTEN.items():
        files = pool_files(pool)
        assert len(files) == n_exams, pool
        for f in files:
            d = json.loads(f.read_text("utf-8"))
            assert lo <= len(d["items"]) <= hi, f
            for it in d["items"]:
                assert it["verified"], (it["id"], it["issues"])
                assert it["pages"] and it["intent"] and it["fields"] and it["answer_regions"], it["id"]
    for pool, (n_exams, (lo, hi)) in ESSAY.items():
        files = pool_files(pool)
        assert len(files) == n_exams, pool
        for f in files:
            d = json.loads(f.read_text("utf-8"))
            assert lo <= len(d["items"]) <= hi, f
            assert set(d["limits"]) == {"ア", "イ", "ウ"}, f
            assert all(d["limits"][k]["max"] for k in "アイウ"), f
            for it in d["items"]:
                assert it["pages"] and it["intent"], it["id"]


def test_no_answer_items_are_not_served():
    cat = Catalog()
    for iid in NO_ANSWER:
        assert iid not in cat.items or not cat.items[iid].get("verified")


def test_manifest_matches_cached_pdfs():
    manifest = json.loads((ROOT / "content/sources/manifest.json").read_text("utf-8"))["documents"]
    cache = ROOT / "var" / "sources"
    checked = 0
    for doc_id, m in manifest.items():
        p = cache / f"{doc_id}.pdf"
        if p.exists():
            assert hashlib.sha256(p.read_bytes()).hexdigest() == m["sha256"], doc_id
            checked += 1
        assert m["url"].startswith("https://www.ipa.go.jp/")
    if not checked:
        pytest.skip("原本PDFが未取得（python -m tools.ingest.fetch）")


def test_known_answers_spot_check():
    """独立に確かめた正答（問題を解いて確認）との一致。"""
    cat = Catalog()
    assert cat.item("ipa:2025r07h:st:am2:q04")["answer"] == "ア"   # DCF: 83+69+57-150=59
    assert cat.item("ipa:2013h25a:st:am2:q12")["answer"] == "エ"   # バイラルマーケティング
    assert cat.item("ipa:2025r07h:st:am2:q01")["answer"] == "エ"   # ロジスティック回帰分析


def test_course_definition_references_valid_pools():
    cat = Catalog()
    st = cat.courses["ipa-st"]
    assert [s.id for s in st.subjects] == ["A1", "A2", "B1", "B2"]
    assert [s.legacy_name for s in st.subjects] == ["午前Ⅰ", "午前Ⅱ", "午後Ⅰ", "午後Ⅱ"]
    assert cat.citation(st, cat.item("ipa:2025r07h:st:am2:q12")) == "出典：令和7年度 春期 ITストラテジスト試験 午前Ⅱ 問12"
    assert cat.citation(st, cat.item("ipa:2019r01a:koudo:am1:q03")) == "出典：令和元年度 秋期 ITストラテジスト試験 午前Ⅰ 問3"
    sc = cat.courses["ipa-sc"]
    assert [s.id for s in sc.subjects] == ["A1", "A2", "B"]
    assert cat.citation(sc, cat.item("ipa:2025r07a:sc:pm:q1")) == "出典：令和7年度 秋期 情報処理安全確保支援士試験 午後 問1"
    assert cat.citation(sc, cat.item("ipa:2020r02o:sc:am2:q01")) == "出典：令和2年度 10月 情報処理安全確保支援士試験 午前Ⅱ 問1"
    # 平成28年度は前身の情報セキュリティスペシャリスト試験
    assert cat.citation(sc, cat.item("ipa:2016h28a:sc:pm1:q1")) == "出典：平成28年度 秋期 情報セキュリティスペシャリスト試験 午後Ⅰ 問1"


@pytest.mark.parametrize("course,b2", [("ipa-sa", "essay"), ("ipa-pm", "essay"), ("ipa-sm", "essay"), ("ipa-au", "essay"),
                                       ("ipa-es", "essay"), ("ipa-nw", "written"), ("ipa-db", "written")])
def test_koudo_courses(course, b2):
    cat = Catalog()
    c = cat.courses[course]
    assert [s.id for s in c.subjects] == ["A1", "A2", "B1", "B2"]
    assert [s.module for s in c.subjects] == ["mcq", "mcq", "written", b2]
    assert c.subjects[0].pools == ["ipa-koudo-am1"]
    for s in c.subjects:
        assert cat.subject_items(c, s.id), (course, s.id)
    if b2 == "essay":
        assert c.essay_guide["role"] and c.essay_guide["flow"]


def test_ap_course_and_citations():
    cat = Catalog()
    ap = cat.courses["ipa-ap"]
    assert [(s.id, s.module) for s in ap.subjects] == [("A", "mcq"), ("B", "written")]
    assert cat.citation(ap, cat.item("ipa:2025r07h:ap:am:q01")) == "出典：令和7年度 春期 応用情報技術者試験 午前 問1"
    assert cat.citation(ap, cat.item("ipa:2020r02o:ap:pm:q11")) == "出典：令和2年度 10月 応用情報技術者試験 午後 問11"
    sa = cat.courses["ipa-sa"]
    assert cat.citation(sa, cat.item("ipa:2025r07h:sa:pm2:q1")) == "出典：令和7年度 春期 システムアーキテクト試験 午後Ⅱ 問1"


def test_setsumon_regions_cover_every_question_and_are_reviewed():
    """回答欄に出す設問の切り抜き: 公式の設問の並びと一致し、目視確認の記録が範囲のハッシュに結び付いている。"""
    from tools.ingest.setsumon import expected_keys, regions_hash
    review = yaml.safe_load((ROOT / "content/sources/overrides/setsumon_review.yaml").read_text("utf-8"))
    for pool in SETSUMON_POOLS:
        for f in pool_files(pool):
            d = json.loads(f.read_text("utf-8"))
            assert review["regions_sha256"][f"{d['exam']}_{d['part']}"] == regions_hash(d["items"]), f.name
            assert d["setsumon_review"], f"{f.name}: 設問の範囲の目視確認記録とハッシュが一致しない"
            for it in d["items"]:
                assert list(it["setsumon_regions"]) == expected_keys(it, d["format"]), it["id"]
                assert not it["setsumon_issues"], it["id"]
                for regs in it["setsumon_regions"].values():
                    assert all(r["page"] in it["pages"] and r["rect"][3] - r["rect"][1] > 12 for r in regs), it["id"]


def test_unreviewed_setsumon_regions_are_not_served(tmp_path):
    """確認記録と一致しない回の設問の範囲は、カタログに載せない（画面に出さない）。"""
    import shutil
    shutil.copytree(ROOT / "content", tmp_path / "content")
    f = tmp_path / "content/pools/ipa-st-pm1/2025r07h.json"
    d = json.loads(f.read_text("utf-8"))
    d["setsumon_review"] = None
    f.write_text(json.dumps(d, ensure_ascii=False), "utf-8")
    cat = Catalog(tmp_path / "content", ROOT / "var" / "sources")
    assert cat.item("ipa:2025r07h:st:pm1:q1")["setsumon_regions"] == {}
    assert cat.item("ipa:2024r06h:st:pm1:q1")["setsumon_regions"]


def test_pm2_comments_without_headings():
    """R1以前の採点講評は「問N」の見出し行が無く、「問N（題名）では，…」の段落で区切る。"""
    from tools.ingest.pm import parse_paragraphs
    lines = ["平成24 年度 秋期 IT ストラテジスト試験 採点講評", "午後Ⅱ試験", "全問に共通して，重要で", "ある。",
             "問1（事業戦略について）では，中核であ", "った。", "問2（計画について）", "論述されていた。"]
    assert parse_paragraphs(lines) == {"common": "全問に共通して，重要である。",
                                       "1": "問1（事業戦略について）では，中核であった。",
                                       "2": "問2（計画について）論述されていた。"}
    from app.content.catalog import get_catalog
    pm2 = [i for i in get_catalog().items.values() if i["pool"] == "ipa-st-pm2"]
    assert all(i["comment"] for i in pm2) and all(i["comment_common"] for i in pm2)
