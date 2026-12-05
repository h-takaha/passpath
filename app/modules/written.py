"""学習モジュール: 記述式（written）。問題文から根拠を探し、要求された内容を短く答える練習。

答案は設問ごとに保存し、提出後に公式解答例（原本）と採点講評を開示する。AIの講評は推定評価として扱う。
"""
from __future__ import annotations

import json

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel

from ..ai import service as ai
from ..ai.prompts import written_feedback_prompt
from ..api.common import ctx, get_course, item_payload
from ..db import now_iso
from ..engine import study
from ..engine.srs import next_state

router = APIRouter()


def _row(r) -> dict:
    d = dict(r)
    d["answers"] = json.loads(d["answers"])
    d["self_grades"] = json.loads(d["self_grades"])
    return d


@router.get("/api/courses/{cid}/written")
def list_written(cid: str, request: Request):
    db, cat = ctx(request)
    course = get_course(cat, cid)
    sub = next(s for s in course.subjects if s.module == "written")
    drafts = {r["item_id"]: _row(r) for r in db.q("SELECT * FROM written_answers WHERE course=? ORDER BY id", (cid,))}
    out = []
    for it in cat.subject_items(course, sub.id):
        d = drafts.get(it["id"])
        out.append({"id": it["id"], "label": f"{it['exam_label']} {it['part_label']} 問{it['no']}", "exam": it["exam"], "no": it["no"],
                    "intent": it["intent"][:140], "status": ("submitted" if d and d["submitted_at"] else "draft" if d else "new"),
                    "self_grades": d["self_grades"] if d else {},
                    "has_reader_material": bool(request.app.state.reader_materials.path(it["id"]))})
    return {"subject": sub.to_dict(), "items": out}


@router.get("/api/courses/{cid}/written/{item_id}")
def get_written(cid: str, item_id: str, request: Request):
    db, cat = ctx(request)
    course = get_course(cat, cid)
    item = cat.items.get(item_id)
    if not item or item["format"] != "written":
        raise HTTPException(404)
    r = db.one("SELECT * FROM written_answers WHERE course=? AND item_id=? ORDER BY id DESC LIMIT 1", (cid, item_id))
    draft = _row(r) if r else None
    reveal = bool(draft and draft["submitted_at"])
    payload = item_payload(cat, course, item, reveal=reveal)
    payload["reader_material"] = request.app.state.reader_materials.info(cid, item_id) if reveal else None
    return {"item": payload, "draft": draft,
            "thread": f"{cid}:{item_id}:written"}


class WrittenSave(BaseModel):
    answers: dict[str, str]
    elapsed_sec: int = 0


@router.put("/api/courses/{cid}/written/{item_id}")
def save_written(cid: str, item_id: str, w: WrittenSave, request: Request):
    db, cat = ctx(request)
    get_course(cat, cid)
    if item_id not in cat.items:
        raise HTTPException(404)
    r = db.one("SELECT * FROM written_answers WHERE course=? AND item_id=? ORDER BY id DESC LIMIT 1", (cid, item_id))
    ts = now_iso()
    with db.tx() as c:
        if r:
            c.execute("UPDATE written_answers SET answers=?, elapsed_sec=elapsed_sec+?, updated_at=? WHERE id=?",
                      (json.dumps(w.answers, ensure_ascii=False), max(0, w.elapsed_sec), ts, r["id"]))
        else:
            c.execute("INSERT INTO written_answers(course, item_id, answers, elapsed_sec, created_at, updated_at) "
                      "VALUES (?,?,?,?,?,?)", (cid, item_id, json.dumps(w.answers, ensure_ascii=False),
                                               max(0, w.elapsed_sec), ts, ts))
    study.add_activity(db, cid, "written", w.elapsed_sec)
    return {"ok": True, "saved_at": ts}


class SubmitIn(BaseModel):
    ai_feedback: bool = True
    provider: str = "local"
    codex_model: str | None = None   # Codex のモデル（一覧に無いものは既定に戻す）
    codex_effort: str | None = None  # Codex の推論の深さ


@router.post("/api/courses/{cid}/written/{item_id}/submit")
def submit_written(cid: str, item_id: str, s: SubmitIn, request: Request):
    db, cat = ctx(request)
    get_course(cat, cid)
    item = cat.items.get(item_id)
    r = db.one("SELECT * FROM written_answers WHERE course=? AND item_id=? ORDER BY id DESC LIMIT 1", (cid, item_id))
    if not item or not r:
        raise HTTPException(400, "答案が保存されていません")
    with db.tx() as c:
        c.execute("UPDATE written_answers SET submitted_at=COALESCE(submitted_at, ?) WHERE id=?", (now_iso(), r["id"]))
    out = {"ok": True}
    if s.ai_feedback:
        answers = json.loads(r["answers"])
        out.update(ai.ask(db, cat, thread=f"{cid}:{item_id}:written", course_id=cid, item_id=item_id, kind="written",
                          text=written_feedback_prompt(item, answers), provider=s.provider,
                          display="答案を添削してください（AI推定評価）",
                          codex={"model": s.codex_model, "effort": s.codex_effort}))
    return out


class GradeIn(BaseModel):
    grades: dict[str, str]  # 設問キー → good / partial / miss


@router.post("/api/courses/{cid}/written/{item_id}/grade")
def grade_written(cid: str, item_id: str, g: GradeIn, request: Request):
    """公式解答例と見比べた自己採点。設問単位の正誤として履歴とSRSに入れる（復習の対象にするため）。"""
    db, cat = ctx(request)
    course = get_course(cat, cid)
    item = cat.items.get(item_id)
    r = db.one("SELECT * FROM written_answers WHERE course=? AND item_id=? ORDER BY id DESC LIMIT 1", (cid, item_id))
    if not item or not r:
        raise HTTPException(400)
    grades = {k: v for k, v in g.grades.items() if v in ("good", "partial", "miss")}
    with db.tx() as c:
        c.execute("UPDATE written_answers SET self_grades=? WHERE id=?", (json.dumps(grades), r["id"]))
    sub = course.subject_for_pool(item["pool"])
    if grades:
        ok = sum(1 for v in grades.values() if v == "good") / len(grades)
        st = db.one("SELECT step FROM item_state WHERE course=? AND item_id=?", (cid, item_id))
        step, due = next_state(st["step"] if st else 0, ok >= 0.6, 3 if ok >= 0.8 else 1)
        with db.tx() as c:
            c.execute("INSERT INTO attempts(course, subject, item_id, mode, choice, correct, confidence, created_at) "
                      "VALUES (?,?,?,?,?,?,?,?)", (cid, sub.id, item_id, "written", json.dumps(grades), int(ok >= 0.6),
                                                   3 if ok >= 0.8 else 1, now_iso()))
            c.execute("INSERT INTO item_state(course, item_id, subject, step, due_on, last_at, last_correct, attempts, wrong) "
                      "VALUES (?,?,?,?,?,?,?,1,?) ON CONFLICT(course, item_id) DO UPDATE SET step=excluded.step, "
                      "due_on=excluded.due_on, last_at=excluded.last_at, last_correct=excluded.last_correct, "
                      "attempts=attempts+1, wrong=wrong+excluded.wrong",
                      (cid, item_id, sub.id, step, due.isoformat(), now_iso(), int(ok >= 0.6), int(ok < 0.6)))
    return {"ok": True}


@router.post("/api/courses/{cid}/written/{item_id}/retry")
def retry_written(cid: str, item_id: str, request: Request):
    """同じ問題を新しい答案で解き直す（前の答案は履歴に残る）。"""
    db, cat = ctx(request)
    get_course(cat, cid)
    ts = now_iso()
    with db.tx() as c:
        c.execute("INSERT INTO written_answers(course, item_id, created_at, updated_at) VALUES (?,?,?,?)", (cid, item_id, ts, ts))
    return {"ok": True}
