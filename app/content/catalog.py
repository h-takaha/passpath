"""教材カタログ: コース定義・問題プール・分類を読み込み、問題を引けるようにする（読み取り専用）。

教材はファイル（content/）が正本で、DBには置かない。DBに入るのは利用者の学習状態だけ。
コースは pools を参照するだけなので、同じプール（例: 高度共通の午前Ⅰ）を複数コースで共有できる。
"""
from __future__ import annotations

import json
from dataclasses import dataclass, field
from datetime import date
from functools import cached_property
from pathlib import Path

import pymupdf
import yaml

from .generated import review_hash

ROOT = Path(__file__).resolve().parents[2]
CONTENT = ROOT / "content"
SOURCES = ROOT / "var" / "sources"

# モジュールごとに扱える問題の形式。mcq4 は原本PDFの切り抜きを出す四肢択一（IPA）、
# mcqx は本文テキストの択一・複数選択（選択肢数は可変。生成プール用）。
MODULE_FORMATS = {"mcq": {"mcq4", "mcqx"}, "written": {"written"}, "essay": {"essay"}}
MCQ4_CHOICES = ("ア", "イ", "ウ", "エ")
GENERATED = "ai_generated"  # 生成プールの provenance（DESIGN.md「生成プール」）


def normalize_choice(item: dict, choice: str | list[str]) -> str | None:
    """回答を比較用の文字列にする。不正な回答は None。
    mcqx の複数選択は選択肢キーを重複なく並べ替えて「,」で結ぶ（"D,B" と ["B","D"] は同じ "B,D"）。"""
    if item["format"] == "mcqx":
        keys = choice.split(",") if isinstance(choice, str) else list(choice)
        keys = sorted({k.strip() for k in keys if k.strip()})
        valid = {c["key"] for c in item["choices"]}
        if not keys or not set(keys) <= valid:
            return None
        return ",".join(keys)
    return choice if isinstance(choice, str) and choice in MCQ4_CHOICES else None


@dataclass
class Subject:
    id: str
    name: str
    legacy_name: str
    module: str
    pools: list[str]
    format: str
    minutes: int
    questions: int
    answer_count: int
    pass_rule: dict
    points_per_question: float | None = None
    exemptable: bool = False
    exemption_note: str = ""

    def to_dict(self) -> dict:
        return {
            "id": self.id, "name": self.name, "legacy_name": self.legacy_name, "module": self.module,
            "format": self.format, "minutes": self.minutes, "questions": self.questions,
            "answer_count": self.answer_count, "pass": self.pass_rule, "exemptable": self.exemptable,
            "exemption_note": self.exemption_note,
        }


# 論述（essay）の指導の観点。資格ごとの立場と、つながりを見る対象だけが変わる。既定はITストラテジスト
ESSAY_DEFAULT = {
    "role": "ITストラテジスト", "stance": "経営・事業の立場", "link": "経営課題とIT施策のつながり",
    "flow": "経営課題 → 自分の判断 → 施策 → 成果",
    "analysis_example": "例: 背景にある経営上の課題／○○の必要性／経営層への説明 …",
}


@dataclass
class Course:
    id: str
    name: str
    short_name: str
    provider: str
    citation_exam_name: str
    edition: str
    edition_note: str
    official_url: str
    past_questions_url: str
    past_questions_label: str
    taxonomy: str | None
    exam_windows: list[dict]
    subjects: list[Subject]
    extensions: list[str] = field(default_factory=list)
    # 今日の学習の設定。require_infographic: 図解生成済みの問題だけを新規に出すか（IPAの既定）
    plan: dict = field(default_factory=dict)
    # 論述の指導の観点（ESSAY_DEFAULT を上書きする項目だけを定義に書く）
    essay: dict = field(default_factory=dict)

    @property
    def essay_guide(self) -> dict:
        return {**ESSAY_DEFAULT, **self.essay}

    @property
    def require_infographic(self) -> bool:
        return self.plan.get("require_infographic", True)

    def subject(self, sid: str) -> Subject:
        return next(s for s in self.subjects if s.id == sid)

    def subject_for_pool(self, pool: str) -> Subject | None:
        return next((s for s in self.subjects if pool in s.pools), None)

    def window_for(self, sid: str) -> dict | None:
        return next((w for w in self.exam_windows if sid in w["subjects"]), None)

    def to_dict(self) -> dict:
        return {
            "id": self.id, "name": self.name, "short_name": self.short_name, "provider": self.provider,
            "edition": self.edition, "edition_note": self.edition_note, "official_url": self.official_url,
            "past_questions_url": self.past_questions_url, "past_questions_label": self.past_questions_label,
            "exam_windows": self.exam_windows,
            "subjects": [s.to_dict() for s in self.subjects], "extensions": self.extensions,
            "require_infographic": self.require_infographic, "essay": self.essay_guide,
        }


class Catalog:
    def __init__(self, content_dir: Path = CONTENT, sources_dir: Path = SOURCES):
        self.content_dir = content_dir
        self.sources_dir = sources_dir
        self.manifest = json.loads((content_dir / "sources" / "manifest.json").read_text("utf-8"))["documents"]
        self.taxonomies = {}
        for p in (content_dir / "taxonomies").glob("*.yaml"):
            t = yaml.safe_load(p.read_text("utf-8"))
            self.taxonomies[t["id"]] = t
        self.fields = {
            tid: {f["id"]: {"id": f["id"], "name": f["name"], "group": g["name"]} for g in t["groups"] for f in g["fields"]}
            for tid, t in self.taxonomies.items()
        }
        self.pools: dict[str, list[dict]] = {}
        self.items: dict[str, dict] = {}
        for pool_dir in sorted((content_dir / "pools").iterdir()):
            self._load_pool(pool_dir)
        self.courses: dict[str, Course] = {}
        defs = [yaml.safe_load(p.read_text("utf-8")) for p in sorted((content_dir / "courses").glob("*.yaml"))]
        # トップに並べる順（order が小さい順、同じならファイル名順）
        for c in sorted(defs, key=lambda c: c.get("order", 0)):
            subjects = [Subject(
                id=s["id"], name=s["name"], legacy_name=s.get("legacy_name", ""), module=s["module"],
                pools=s["pools"], format=s["format"], minutes=s["minutes"], questions=s["questions"],
                answer_count=s["answer_count"], pass_rule=s.get("pass", {}),
                points_per_question=s.get("points_per_question"), exemptable=s.get("exemptable", False),
                exemption_note=s.get("exemption_note", ""),
            ) for s in c["subjects"]]
            for s in subjects:
                for pool in s.pools:
                    if pool not in self.pools:
                        raise ValueError(f"course {c['id']}: subject {s.id} references unknown pool {pool}")
                    fmt = {it["format"] for it in self.pools[pool]}
                    if fmt - MODULE_FORMATS[s.module]:
                        raise ValueError(f"course {c['id']}: pool {pool} format {fmt} does not match module {s.module}")
            self.courses[c["id"]] = Course(
                id=c["id"], name=c["name"], short_name=c.get("short_name", c["name"]), provider=c.get("provider", ""),
                citation_exam_name=c.get("citation_exam_name", c["name"]), edition=str(c.get("edition", "")),
                edition_note=c.get("edition_note", ""), official_url=c.get("official_url", ""),
                past_questions_url=c.get("past_questions_url", ""),
                past_questions_label=c.get("past_questions_label", "過去問題（IPA）"), taxonomy=c.get("taxonomy"),
                exam_windows=c.get("exam_windows", []), subjects=subjects, extensions=c.get("extensions", []),
                plan=c.get("plan", {}), essay=c.get("essay", {}),
            )

    def _load_pool(self, pool_dir: Path) -> None:
        fields_path = pool_dir / "fields.json"
        fields = json.loads(fields_path.read_text("utf-8")) if fields_path.exists() else {}
        tax = fields.get("taxonomy")
        items: list[dict] = []
        for f in sorted(pool_dir.glob("*.json"), reverse=True):
            if f.name == "fields.json":
                continue
            d = json.loads(f.read_text("utf-8"))
            generated = d.get("provenance") == GENERATED
            if d["format"] == "mcqx" and not generated:
                raise ValueError(f"{f}: mcqx は生成プール（provenance: {GENERATED}）だけで使う")
            for it in d["items"]:
                item = dict(it)
                item.update({
                    "pool": d["pool"], "exam": d["exam"], "exam_label": d["exam_label"], "part": d["part"],
                    "part_label": d["part_label"], "format": d["format"],
                    # 生成プールには原本PDFが無い（出典は各問の sources）
                    "question_doc": None if generated else d["question_doc"]["id"],
                    "answer_doc": None if generated else d["answer_doc"]["id"],
                    "comment_doc": d.get("comment_doc", {}).get("id"),
                    "comment_common": d.get("comment_common", ""),
                    "provenance": d.get("provenance", "official"),
                })
                if d.get("citation_exam_name"):
                    # 試験名が変わった回（例: 支援士試験の前身、情報セキュリティスペシャリスト試験）の出典表記
                    item["citation_exam_name"] = d["citation_exam_name"]
                if generated:
                    self._check_generated(f, item)
                    # 生成問題の分野は生成時に割り当てたタスク（推定ではない）
                    tax_g = d.get("taxonomy")
                    if tax_g in self.fields and item["task"] in self.fields[tax_g]:
                        fd = self.fields[tax_g][item["task"]]
                        item.update({"field": item["task"], "field_name": fd["name"], "field_group": fd["group"],
                                     "topic": item.get("topic", ""), "field_provenance": "generated"})
                    else:
                        raise ValueError(f"{f}: {item['id']} の task {item['task']} が分野体系 {tax_g} にない")
                    if item["format"] == "mcqx":
                        item["answer"] = normalize_choice(item, item["answer"])
                if d["format"] == "essay":
                    item["limits"] = d.get("limits", {})
                # 設問の切り抜きは、目視確認の記録（範囲ハッシュ）と一致する回のものだけを使う
                if not d.get("setsumon_review"):
                    item["setsumon_regions"] = {}
                fc = (fields.get("items") or {}).get(it["id"])
                if fc and tax in self.fields:
                    item["field"] = fc["field"]
                    item["field_name"] = self.fields[tax][fc["field"]]["name"]
                    item["field_group"] = self.fields[tax][fc["field"]]["group"]
                    item["topic"] = fc.get("topic", "")
                    item["field_provenance"] = fields.get("provenance", "estimated")
                items.append(item)
                self.items[item["id"]] = item
            self.pools[d["pool"]] = items
        if pool_dir.name not in self.pools:
            self.pools[pool_dir.name] = []

    @staticmethod
    def _check_generated(path: Path, item: dict) -> None:
        """生成問題の必須項目。根拠URL・生成の記録・担当タスクの無い問題は教材にしない。"""
        iid = item.get("id", "?")
        for k in ("id", "no", "task", "stem", "choices", "answer", "select", "sources", "generated", "verified"):
            if k not in item:
                raise ValueError(f"{path}: {iid} に {k} がない")
        if not item["sources"] or not all(str(s.get("url", "")).startswith("https://") for s in item["sources"]):
            raise ValueError(f"{path}: {iid} の根拠URLがない")
        keys = [c["key"] for c in item["choices"]]
        if len(keys) != len(set(keys)) or not 3 <= len(keys) <= 6:
            raise ValueError(f"{path}: {iid} の選択肢キーが不正")
        ans = normalize_choice(item, item["answer"])
        if ans is None or len(ans.split(",")) != item["select"]:
            raise ValueError(f"{path}: {iid} の正答が選択肢・選ぶ数（select）と合わない")
        if item["verified"] and not item.get("review", {}).get("sha256"):
            raise ValueError(f"{path}: {iid} は確認の記録（review.sha256）が無いのに verified")
        if item["verified"] and item["review"]["sha256"] != review_hash(item):
            # 確認した後に中身が変わった: 出題せず、確認し直すまで隔離する
            item["verified"] = False
            item["issues"] = list(item.get("issues", [])) + ["確認後に内容が変わったため未確認（確認し直す）"]

    # --- 問題の取得 -----------------------------------------------------------------
    def item(self, item_id: str) -> dict:
        return self.items[item_id]

    def subject_items(self, course: Course, sid: str, verified_only: bool = True) -> list[dict]:
        out = []
        for pool in course.subject(sid).pools:
            out += [i for i in self.pools[pool] if i["verified"] or not verified_only]
        return out

    def citation(self, course: Course, item: dict) -> str:
        if item.get("provenance") == GENERATED:
            return f"AI生成問題（{course.citation_exam_name} タスク{item['task']}）{item['exam_label']} 問{item['no']}"
        name = item.get("citation_exam_name") or course.citation_exam_name
        return f"出典：{item['exam_label']} {name} {item['part_label']} 問{item['no']}"

    def source_info(self, doc_id: str | None) -> dict | None:
        if not doc_id:
            return None
        m = self.manifest.get(doc_id, {})
        return {"id": doc_id, "url": m.get("url"), "sha256": m.get("sha256"), "retrieved_at": m.get("retrieved_at")}

    @cached_property
    def _docs(self) -> dict[str, pymupdf.Document]:
        return {}

    def doc(self, doc_id: str) -> pymupdf.Document:
        if doc_id not in self._docs:
            path = self.sources_dir / f"{doc_id}.pdf"
            if not path.exists():
                raise FileNotFoundError(f"原本PDFがありません: {path}（python -m tools.ingest.fetch で取得）")
            self._docs[doc_id] = pymupdf.open(path)
        return self._docs[doc_id]

    def days_until(self, course: Course, sid: str, today: date) -> int | None:
        w = course.window_for(sid)
        if not w:
            return None
        return (date.fromisoformat(w["start"]) - today).days


_catalog: Catalog | None = None


def get_catalog() -> Catalog:
    global _catalog
    if _catalog is None:
        _catalog = Catalog()
    return _catalog
