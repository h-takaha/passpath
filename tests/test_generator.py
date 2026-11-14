"""生成ツール（tools.generate.saa）: 出題計画・形の検査・根拠の照合・記録。Codex とWebは呼ばない。"""
import json
import shutil
from pathlib import Path

import pytest
import yaml

from app.ai.providers import Result
from app.content.catalog import Catalog
from tools.generate import pages, saa

ROOT = Path(__file__).resolve().parents[1]
PAGE = ("Gateway endpoints for Amazon S3. You can access Amazon S3 from your VPC using gateway VPC endpoints. "
        "There is no additional charge for using gateway endpoints. " * 4)
URL = "https://docs.aws.amazon.com/vpc/latest/privatelink/vpc-endpoints-s3.html"

ITEM = {"topic": "S3へのプライベート接続", "stem": "プライベートサブネットからS3へ…どうすべきか。",
        "choices": [{"key": k, "text": t} for k, t in zip("ABCD", ["ゲートウェイエンドポイント", "NATインスタンス", "パブリックサブネット", "VPN"])],
        "answer": ["A"], "select": 1,
        "rationale": [{"key": k, "correct": k == "A", "claim": f"主張{k}", "reason": f"理由{k}"} for k in "ABCD"],
        "sources": [{"url": URL, "note": "追加料金なし"}]}


def ground_reply(verdict="supported", quote="There is no additional charge for using gateway endpoints."):
    return {"verdict": verdict, "answer_supported": verdict == "supported", "unique_answer": True,
            "choices": [{"key": k, "ok": True, "note": ""} for k in "ABCD"],
            "evidence": [{"url": URL, "quote": quote}], "summary": "本文と一致"}


@pytest.fixture()
def env(tmp_path, monkeypatch):
    shutil.copytree(ROOT / "content", tmp_path / "content")
    for f in (tmp_path / "content/pools/aws-saa-gen").glob("*.json"):
        if f.name != "2026g00.json":
            f.unlink()  # 記録済みの生成問題に左右されないよう、見本だけにする
    monkeypatch.setattr(saa, "CONTENT", tmp_path / "content")
    monkeypatch.setattr(saa, "POOL_DIR", tmp_path / "content/pools/aws-saa-gen")
    monkeypatch.setattr(saa, "GEN", tmp_path / "gen")
    monkeypatch.setattr(pages, "fetch", lambda url, **_: {"url": url, "final_url": url, "sha256": "x" * 64,
                                                          "retrieved_at": "2026-11-14T00:00:00+00:00", "text": PAGE})
    # record-review の最後の検査は一時コピーの教材で行う
    monkeypatch.setattr(saa, "Catalog", lambda *a, **k: Catalog(tmp_path / "content", ROOT / "var" / "sources")
                        if not a and not k else Catalog(*a, **k))
    saa.Catalog._check_generated = Catalog._check_generated
    replies = []

    def fake_generate(self, system, messages, images=None, codex=None):
        return Result(json.dumps(replies.pop(0), ensure_ascii=False), "codex", "fake high")
    monkeypatch.setattr(saa.CodexProvider, "generate", fake_generate)
    return tmp_path, replies


def test_plan_follows_domain_weights():
    tax = yaml.safe_load((ROOT / "content/taxonomies/aws-saa-c03.yaml").read_text("utf-8"))
    slots = saa.plan_tasks(tax, 10, "2026g01")
    by_group = {}
    for s in slots:
        by_group[s["group"][:3]] = by_group.get(s["group"][:3], 0) + 1
    assert by_group == {"分野1": 3, "分野2": 3, "分野3": 2, "分野4": 2}
    assert saa.plan_tasks(tax, 10, "2026g01") == slots  # 同じ batch なら同じ計画（再実行で続きから）


def test_check_shape_rejects_inconsistent_items():
    assert saa.check_shape(dict(ITEM, task="4.4"), 1) == []
    bad = dict(ITEM, task="4.4", rationale=[dict(r, correct=r["key"] == "B") for r in ITEM["rationale"]])
    assert any("食い違う" in e for e in saa.check_shape(bad, 1))
    assert saa.check_shape(dict(ITEM, task="4.4", sources=[{"url": "https://example.com/x"}]), 1)
    assert saa.check_shape(dict(ITEM, task="4.4"), 2)  # 複数選択の指定なのに4択・1つ


def run(args):
    return saa.main(args)


def test_generate_ground_sheet_record(env, capsys):
    tmp, replies = env
    replies += [ITEM, ground_reply(),                                      # 通る
                ITEM, ground_reply(quote="This sentence is not on the page at all."),  # 引用が本文に無い
                ITEM, ground_reply(verdict="contradicted")]              # 食い違う
    # 3問とも単一選択にする
    assert run(["generate", "--batch", "2026g01", "--count", "3", "--multi-ratio", "0", "--revisions", "0"]) == 0
    data = saa.load("2026g01")
    status = [c["status"] for c in data["candidates"]]
    assert status == ["grounded", "rejected", "rejected"]
    assert "本文に実在する引用がない" in data["candidates"][1]["reasons"]
    # 再実行は作成済みを飛ばす（Codex を呼ばない）
    assert run(["generate", "--batch", "2026g01", "--count", "3", "--multi-ratio", "0", "--revisions", "0"]) == 0
    assert run(["sheet", "--batch", "2026g01"]) == 0
    sheet = (tmp / "gen/2026g01/sheet.html").read_text("utf-8")
    assert "✓ 本文に実在" in sheet and "✗ 本文に無い" in sheet
    # 照合に落ちた候補は記録できない
    with pytest.raises(SystemExit):
        run(["record-review", "--batch", "2026g01", "--accept", "c01,c02", "--reviewer", "claude-test"])
    assert not (tmp / "content/pools/aws-saa-gen/2026g01.json").exists()
    with pytest.raises(SystemExit):  # 生成と同じAIは点検者にできない
        run(["record-review", "--batch", "2026g01", "--accept", "c01", "--reviewer", "fake"])
    assert run(["record-review", "--batch", "2026g01", "--accept", "c01", "--reviewer", "claude-test"]) == 0
    cat = Catalog(tmp / "content", ROOT / "var" / "sources")
    it = cat.items["gen:aws-saa:2026g01:q01"]
    assert it["verified"] and it["provenance"] == "ai_generated" and it["answer"] == "A"
    assert it["grounding"]["evidence"] and all(e["found"] for e in it["grounding"]["evidence"])
    assert it["review"]["reviewer"] == "claude-test" and it["review"]["checks"] == ["grounding", "ai-review"]
    assert cat.subject_items(cat.courses["aws-saa"], "SAA") == [it]


def test_quote_matching_ignores_whitespace_and_quotes():
    text = "There is no additional\n charge for using “gateway” endpoints."
    assert pages.quote_in('There is no additional charge for using "gateway" endpoints.', text)
    assert not pages.quote_in("short", text)
    assert not pages.allowed("http://docs.aws.amazon.com/x") and not pages.allowed("https://evil.example/x")


def test_rejected_candidate_is_revised_with_feedback(env):
    tmp, replies = env
    fixed = dict(ITEM, stem=ITEM["stem"] + "最もコスト効率が高いものはどれか。")
    replies += [ITEM, ground_reply(verdict="unclear"), fixed, ground_reply()]
    assert run(["generate", "--batch", "2026g02", "--count", "1", "--multi-ratio", "0"]) == 0
    c = saa.load("2026g02")["candidates"][0]
    assert c["status"] == "grounded" and c["item"]["stem"].endswith("どれか。") and "コスト効率" in c["item"]["stem"]
    assert len(c["history"]) == 1 and c["history"][0]["status"] == "rejected" and c["generated"]["revision"] == 1
    # 照合に通った候補は --redo でも作り直さない
    assert run(["generate", "--batch", "2026g02", "--count", "1", "--redo"]) == 0
    assert not replies
