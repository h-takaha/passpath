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

ROOT = Path(__file__).resolve().parents[2]
CONTENT = ROOT / "content"
SOURCES = ROOT / "var" / "sources"

MODULE_FORMATS = {"mcq": "mcq4", "written": "written", "essay": "essay"}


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
    taxonomy: str | None
    exam_windows: list[dict]
    subjects: list[Subject]
    extensions: list[str] = field(default_factory=list)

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
            "past_questions_url": self.past_questions_url, "exam_windows": self.exam_windows,
            "subjects": [s.to_dict() for s in self.subjects], "extensions": self.extensions,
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
        for p in sorted((content_dir / "courses").glob("*.yaml")):
            c = yaml.safe_load(p.read_text("utf-8"))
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
                    if fmt - {MODULE_FORMATS[s.module]}:
                        raise ValueError(f"course {c['id']}: pool {pool} format {fmt} does not match module {s.module}")
            self.courses[c["id"]] = Course(
                id=c["id"], name=c["name"], short_name=c.get("short_name", c["name"]), provider=c.get("provider", ""),
                citation_exam_name=c.get("citation_exam_name", c["name"]), edition=str(c.get("edition", "")),
                edition_note=c.get("edition_note", ""), official_url=c.get("official_url", ""),
                past_questions_url=c.get("past_questions_url", ""), taxonomy=c.get("taxonomy"),
                exam_windows=c.get("exam_windows", []), subjects=subjects, extensions=c.get("extensions", []),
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
            for it in d["items"]:
                item = dict(it)
                item.update({
                    "pool": d["pool"], "exam": d["exam"], "exam_label": d["exam_label"], "part": d["part"],
                    "part_label": d["part_label"], "format": d["format"],
                    "question_doc": d["question_doc"]["id"], "answer_doc": d["answer_doc"]["id"],
                    "comment_doc": d.get("comment_doc", {}).get("id"),
                    "comment_common": d.get("comment_common", ""),
                })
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

    # --- 問題の取得 -----------------------------------------------------------------
    def item(self, item_id: str) -> dict:
        return self.items[item_id]

    def subject_items(self, course: Course, sid: str, verified_only: bool = True) -> list[dict]:
        out = []
        for pool in course.subject(sid).pools:
            out += [i for i in self.pools[pool] if i["verified"] or not verified_only]
        return out

    def citation(self, course: Course, item: dict) -> str:
        unit = "問" if item["format"] != "mcq4" else "問"
        return f"出典：{item['exam_label']} {course.citation_exam_name} {item['part_label']} {unit}{item['no']}"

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
