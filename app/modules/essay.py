"""学習モジュール: 論述式（essay）。AIに書かせるのではなく、本人が合格水準の論文を書けるようにする。

工程: theme（テーマ確認）→ analysis（設問要求の分析）→ experience（使う経験の選択）→ outline（構成）
      → write（執筆）→ feedback（AIフィードバック）→ revise（改善）→ done
本文は自動保存し、節目で版を残す（差分を見て改善を確かめられるように）。
"""
from __future__ import annotations

import json
import re

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel

from ..ai import service as ai
from ..ai.prompts import essay_feedback_prompt, experience_suggest_prompt
from ..api.common import ctx, get_course, item_payload
from ..db import now_iso
from ..engine import study

router = APIRouter()
STAGES = ["theme", "analysis", "experience", "outline", "write", "feedback", "revise", "done"]
JSON_COLS = ("analysis", "experience_ids", "outline", "body")


def _row(r) -> dict:
    d = dict(r)
    for k in JSON_COLS:
        d[k] = json.loads(d[k])
    return d


def _title(it: dict) -> str:
    # 題名（機械読取）: 「問N」だけの行を飛ばし、最初の意味のある行を使う
    return next((t for t in (re.sub(r"^問\s*\d\s*", "", ln).strip() for ln in it["ocr_text"].splitlines()[:4])
                 if len(t) > 4), "")[:60]


@router.get("/api/courses/{cid}/essays")
def list_essays(cid: str, request: Request):
    db, cat = ctx(request)
    course = get_course(cat, cid)
    sub = next(s for s in course.subjects if s.module == "essay")
    mine = {}
    for r in db.q("SELECT * FROM essays WHERE course=? ORDER BY updated_at", (cid,)):
        mine.setdefault(r["item_id"], []).append(_row(r))
    items = []
    for it in cat.subject_items(course, sub.id):
        es = mine.get(it["id"], [])
        items.append({"id": it["id"], "label": f"{it['exam_label']} 問{it['no']}", "exam": it["exam"], "no": it["no"],
                      "title_ocr": _title(it), "intent": it["intent"][:160],
                      "has_reader_material": bool(request.app.state.reader_materials.path(it["id"])),
                      "essays": [{"id": e["id"], "stage": e["stage"], "updated_at": e["updated_at"],
                                  "chars": sum(len(v or "") for v in e["body"].values())} for e in es]})
    return {"subject": sub.to_dict(), "items": items, "stages": STAGES}


@router.get("/api/courses/{cid}/essays/model-answers")
def model_answers(cid: str, request: Request):
    """翔泳社の論文例（出版社の解答例）を問ごとに通して読むための一覧。IPA公式の解答ではない。"""
    db, cat = ctx(request)
    course = get_course(cat, cid)
    sub = next(s for s in course.subjects if s.module == "essay")
    store = request.app.state.reader_materials
    items = []
    for it in cat.subject_items(course, sub.id):
        material = store.info(cid, it["id"])
        if not material:
            continue
        p = item_payload(cat, course, it)
        items.append({"id": it["id"], "label": f"{it['exam_label']} 問{it['no']}", "exam": it["exam"], "no": it["no"],
                      "title_ocr": _title(it), "setsumon_images": p["setsumon_images"], "limits": p["limits"],
                      "intent": p["intent"], "comment": p["comment"], "comment_common": p["comment_common"],
                      "comment_source": p["comment_source"], "material": material})
    items.sort(key=lambda i: (i["exam"], i["no"]), reverse=True)
    return {"subject": sub.to_dict(), "items": items}


class EssayCreate(BaseModel):
    item_id: str


@router.post("/api/courses/{cid}/essays")
def create_essay(cid: str, e: EssayCreate, request: Request):
    db, cat = ctx(request)
    get_course(cat, cid)
    it = cat.items.get(e.item_id)
    if not it or it["format"] != "essay":
        raise HTTPException(404)
    ts = now_iso()
    with db.tx() as c:
        cur = c.execute("INSERT INTO essays(course, item_id, created_at, updated_at) VALUES (?,?,?,?)", (cid, e.item_id, ts, ts))
    return {"essay_id": cur.lastrowid}


@router.get("/api/essays/{eid}")
def get_essay(eid: int, request: Request):
    db, cat = ctx(request)
    r = db.one("SELECT * FROM essays WHERE id=?", (eid,))
    if not r:
        raise HTTPException(404)
    e = _row(r)
    course = get_course(cat, e["course"])
    item = cat.items[e["item_id"]]
    versions = [dict(v) for v in db.q("SELECT id, note, created_at, body FROM essay_versions WHERE essay_id=? ORDER BY id", (eid,))]
    for v in versions:
        v["body"] = json.loads(v["body"])
    payload = item_payload(cat, course, item)
    payload["reader_material"] = request.app.state.reader_materials.info(e["course"], item["id"])
    return {"essay": e, "item": payload, "versions": versions, "stages": STAGES,
            "thread": f"{e['course']}:essay:{eid}", "suggest_thread": f"{e['course']}:essay:{eid}:experience"}


class EssaySave(BaseModel):
    stage: str | None = None
    analysis: dict | None = None
    experience_ids: list[int] | None = None
    outline: dict | None = None
    body: dict | None = None
    elapsed_sec: int = 0
    timer_started_at: str | None = None


@router.put("/api/essays/{eid}")
def save_essay(eid: int, s: EssaySave, request: Request):
    db, _ = ctx(request)
    r = db.one("SELECT * FROM essays WHERE id=?", (eid,))
    if not r:
        raise HTTPException(404)
    sets, args = [], []
    if s.stage:
        if s.stage not in STAGES:
            raise HTTPException(400)
        sets.append("stage=?")
        args.append(s.stage)
    for k in JSON_COLS:
        v = getattr(s, k)
        if v is not None:
            sets.append(f"{k}=?")
            args.append(json.dumps(v, ensure_ascii=False))
    if s.timer_started_at is not None:
        sets.append("timer_started_at=?")
        args.append(s.timer_started_at or None)
    sets += ["elapsed_sec=elapsed_sec+?", "updated_at=?"]
    args += [max(0, s.elapsed_sec), now_iso(), eid]
    with db.tx() as c:
        c.execute(f"UPDATE essays SET {', '.join(sets)} WHERE id=?", args)
    study.add_activity(db, r["course"], "essay", s.elapsed_sec)
    return {"ok": True, "saved_at": now_iso()}


class VersionIn(BaseModel):
    note: str = ""


@router.post("/api/essays/{eid}/versions")
def add_version(eid: int, v: VersionIn, request: Request):
    db, _ = ctx(request)
    r = db.one("SELECT body FROM essays WHERE id=?", (eid,))
    if not r:
        raise HTTPException(404)
    with db.tx() as c:
        c.execute("INSERT INTO essay_versions(essay_id, body, note, created_at) VALUES (?,?,?,?)",
                  (eid, r["body"], v.note, now_iso()))
    return {"ok": True}


class FeedbackIn(BaseModel):
    stage: str = "write"  # analysis | outline | write
    provider: str = "local"
    codex_model: str | None = None   # Codex のモデル（一覧に無いものは既定に戻す）
    codex_effort: str | None = None  # Codex の推論の深さ


@router.post("/api/essays/{eid}/feedback")
def feedback(eid: int, f: FeedbackIn, request: Request):
    db, cat = ctx(request)
    r = db.one("SELECT * FROM essays WHERE id=?", (eid,))
    if not r:
        raise HTTPException(404)
    e = _row(r)
    if f.stage == "write":
        # 評価した時点の本文を版として残す（改善前後を比べられるように）
        with db.tx() as c:
            c.execute("INSERT INTO essay_versions(essay_id, body, note, created_at) VALUES (?,?,?,?)",
                      (eid, r["body"], "AIフィードバック依頼時点", now_iso()))
    label = {"analysis": "設問要求の分析を確認してください", "outline": "論文構成を確認してください",
             "write": "論文を評価してください（AI推定評価）"}.get(f.stage, "確認してください")
    return ai.ask(db, cat, thread=f"{e['course']}:essay:{eid}", course_id=e["course"], item_id=e["item_id"], kind="essay",
                  text=essay_feedback_prompt(e, f.stage, get_course(cat, e["course"]).essay_guide), provider=f.provider, display=label, essay_id=eid,
                  codex={"model": f.codex_model, "effort": f.codex_effort})


class SuggestIn(BaseModel):
    provider: str = "local"
    codex_model: str | None = None   # Codex のモデル（一覧に無いものは既定に戻す）
    codex_effort: str | None = None  # Codex の推論の深さ


@router.post("/api/essays/{eid}/suggest_experiences")
def suggest(eid: int, s: SuggestIn, request: Request):
    db, cat = ctx(request)
    r = db.one("SELECT * FROM essays WHERE id=?", (eid,))
    if not r:
        raise HTTPException(404)
    rows = db.q("SELECT * FROM st_experiences ORDER BY updated_at DESC")
    if not rows:
        raise HTTPException(400, "実務経験が登録されていません。先に実務経験ストックに登録してください。")
    item = cat.items[r["item_id"]]
    return ai.ask(db, cat, thread=f"{r['course']}:essay:{eid}:experience", course_id=r["course"], item_id=r["item_id"],
                  kind="experience", text=experience_suggest_prompt(item, rows), provider=s.provider,
                  display="このテーマに使える登録済みの経験を提案してください", essay_id=eid,
                  meta={"valid_ids": [x["id"] for x in rows]},
                  codex={"model": s.codex_model, "effort": s.codex_effort})
