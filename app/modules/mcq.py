"""学習モジュール: 択一（mcq）。演習・今日の学習・復習・模擬試験のセッションを扱う。

モジュールは資格に依存しない。コース定義の subjects[].module == "mcq" の科目で使われる。
問題の形式は mcq4（四肢択一・原本の切り抜き）と mcqx（本文テキスト・単一／複数選択）。
複数選択の回答は正規化した文字列（"B,D"）で保存し、正答と完全一致したときだけ正解とする。
"""
from __future__ import annotations

import random
import time

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel

from ..api.common import ctx, get_course, item_payload
from ..content.catalog import normalize_choice
from ..db import now_iso
from ..engine import planner, study

router = APIRouter()


@router.get("/api/sessions/{sid}")
def get_session(sid: int, request: Request):
    db, cat = ctx(request)
    s = study.get_session(db, sid)
    if not s:
        raise HTTPException(404)
    course = get_course(cat, s["course"])
    states = study.item_states(db, s["course"])
    mock = s["mode"] == "mock"
    finished = bool(s["finished_at"])
    items = []
    for iid in s["items"]:
        it = cat.items.get(iid)
        if not it:
            continue
        ans = s["answers"].get(iid)
        reveal = (not mock and ans is not None) or (mock and finished)
        p = item_payload(cat, course, it, states.get(iid), reveal=reveal)
        p["reason"] = s["reasons"].get(iid)
        p["response"] = ans
        items.append(p)
    remaining = None
    if s["time_limit_sec"]:
        remaining = max(0, s["time_limit_sec"] - s["elapsed_sec"])
    return {**{k: s[k] for k in ("id", "course", "mode", "title", "cursor", "started_at", "finished_at",
                                 "time_limit_sec", "elapsed_sec", "result", "config")},
            "remaining_sec": remaining, "items": items}


class AnswerIn(BaseModel):
    item_id: str
    choice: str | list[str]  # 複数選択（mcqx）は選択肢キーの配列でもよい
    confidence: int = 2
    elapsed_ms: int = 0


@router.post("/api/sessions/{sid}/answer")
def answer(sid: int, a: AnswerIn, request: Request):
    db, cat = ctx(request)
    s = study.get_session(db, sid)
    if not s or s["finished_at"]:
        raise HTTPException(400, "セッションは終了しています")
    if a.item_id not in s["items"] or a.item_id not in cat.items:
        raise HTTPException(400)
    item = cat.items[a.item_id]
    choice = normalize_choice(item, a.choice)
    if choice is None:
        raise HTTPException(400)
    course = get_course(cat, s["course"])
    sub = course.subject_for_pool(item["pool"])
    correct = choice == item["answer"]
    conf = max(1, min(a.confidence, 3))
    answers = s["answers"]
    if s["mode"] == "mock":
        # 模試は採点まで正誤を出さない。解き直し（選択の変更）を許す
        answers[a.item_id] = {"choice": choice, "confidence": conf, "elapsed_ms": a.elapsed_ms}
        study.update_session(db, sid, answers=answers, cursor=s["items"].index(a.item_id))
        return {"saved": True}
    if a.item_id in answers:  # 同じセッションで二度目の回答は記録しない（戻って見直すだけ）
        prev = answers[a.item_id]
        return {"correct": prev["correct"], "answer": item["answer"], "attempt_id": prev["attempt_id"], "repeat": True}
    rec = study.record_attempt(db, course=course.id, subject=sub.id, item_id=a.item_id, mode=s["mode"], choice=choice,
                               correct=correct, confidence=conf, elapsed_ms=a.elapsed_ms, session_id=sid)
    answers[a.item_id] = {"choice": choice, "confidence": conf, "correct": correct, "attempt_id": rec["attempt_id"]}
    study.update_session(db, sid, answers=answers, cursor=s["items"].index(a.item_id))
    return {"correct": correct, "answer": item["answer"], "attempt_id": rec["attempt_id"], "due_on": rec["due_on"]}


class CursorIn(BaseModel):
    cursor: int
    elapsed_sec: int | None = None


@router.post("/api/sessions/{sid}/cursor")
def set_cursor(sid: int, c: CursorIn, request: Request):
    db, _ = ctx(request)
    s = study.get_session(db, sid)
    if not s:
        raise HTTPException(404)
    fields = {"cursor": max(0, min(c.cursor, len(s["items"]) - 1))}
    if c.elapsed_sec is not None and s["mode"] == "mock":
        fields["elapsed_sec"] = max(s["elapsed_sec"], c.elapsed_sec)
    study.update_session(db, sid, **fields)
    return {"ok": True}


class CauseIn(BaseModel):
    cause: str


@router.post("/api/attempts/{aid}/cause")
def set_cause(aid: int, c: CauseIn, request: Request):
    db, _ = ctx(request)
    try:
        study.set_cause(db, aid, c.cause)
    except ValueError:
        raise HTTPException(400, "unknown cause")
    return {"ok": True}


@router.post("/api/sessions/{sid}/finish")
def finish(sid: int, request: Request):
    db, cat = ctx(request)
    s = study.get_session(db, sid)
    if not s:
        raise HTTPException(404)
    if s["finished_at"]:
        return {"result": s["result"]}
    course = get_course(cat, s["course"])
    result = None
    if s["mode"] == "mock":
        result = _score_mock(db, cat, course, s)
    else:
        n = len(s["answers"])
        ok = sum(1 for a in s["answers"].values() if a.get("correct"))
        result = {"answered": n, "correct": ok, "total": len(s["items"])}
    study.update_session(db, sid, finished_at=now_iso(), result=result)
    return {"result": result}


def _score_mock(db, cat, course, s) -> dict:
    sub = course.subject(s["config"]["subject"])
    # 本番と同じ問数ならIPAの配点、短縮版は100点満点に換算する
    full = len(s["items"]) >= sub.questions and sub.points_per_question
    per_q = sub.points_per_question if full else round(100 / len(s["items"]), 2)
    correct = 0
    by_field: dict[str, list[int]] = {}
    for iid in s["items"]:
        it = cat.items[iid]
        a = s["answers"].get(iid)
        ok = bool(a) and a["choice"] == it["answer"]
        correct += ok
        if it.get("field"):
            by_field.setdefault(it["field_name"], [0, 0])
            by_field[it["field_name"]][0] += ok
            by_field[it["field_name"]][1] += 1
        if a:  # 模試の回答も学習履歴・復習（SRS）に反映する
            study.record_attempt(db, course=course.id, subject=sub.id, item_id=iid, mode="mock", choice=a["choice"],
                                 correct=ok, confidence=a.get("confidence"), elapsed_ms=None, session_id=s["id"])
    study.add_activity(db, course.id, "mock", s["elapsed_sec"])
    score = min(100.0, round(correct * per_q, 1))
    if not sub.points_per_question:
        # 配点が公表されていない試験（AWSのスケールスコアなど）は正答率だけを出し、合否の目安は出さない
        note = f"正答率を100点満点で表示（1問{per_q}点）。本番の採点方式とは異なるため、合否の目安は出しません。"
    else:
        note = ((f"配点: 1問{per_q}点（上限100点）。" if full else f"短縮版のため100点満点に換算（1問{per_q}点）。")
                + "合否の目安は基準点との比較のみで、合格可能性の推定はしない。")
    return {"subject": sub.id, "correct": correct, "total": len(s["items"]), "answered": len(s["answers"]),
            "score": score, "pass_score": sub.pass_rule.get("score"), "points_per_question": per_q,
            "elapsed_sec": s["elapsed_sec"], "by_field": by_field, "note": note}


class MockIn(BaseModel):
    subject: str
    source: str = "mixed"  # mixed | <exam id>
    short: bool = False    # 短縮版（問数・時間とも約1/3）


@router.post("/api/courses/{cid}/mock")
def start_mock(cid: str, m: MockIn, request: Request):
    db, cat = ctx(request)
    course = get_course(cat, cid)
    sub = course.subject(m.subject)
    if sub.module != "mcq":
        raise HTTPException(400, "模擬試験は四択の科目のみ")
    pool = planner.servable(db, cat, course, sub.id)
    n, minutes = sub.questions, sub.minutes
    if m.short:
        n, minutes = max(5, n // 3), max(10, minutes // 3)
    if m.source != "mixed":
        items = sorted([i for i in pool if i["exam"] == m.source], key=lambda i: i["no"])
        if len(items) < sub.questions:
            raise HTTPException(400, "その年度の問題が揃っていません")
        items = items[:n]
        label = f"{items[0]['exam_label']} 実問題セット"
    else:
        # 本番に近づけるため、出題範囲の順（分野番号順）に並べ、年度は混ぜる
        if not pool:
            raise HTTPException(400, "出題できる問題がありません")
        if len(pool) < n:  # 問題が本番の問数に満たないときは、ある分だけで時間も比例して短くする
            minutes, n = max(5, round(minutes * len(pool) / n)), len(pool)
        rnd = random.Random(time.time_ns())
        items = rnd.sample(pool, n)
        items.sort(key=lambda i: (i.get("field") or "99", i["no"]))
        label = "年度ミックス" if len({i["exam"] for i in pool}) > 1 else "ランダム"
    title = f"模擬試験 {sub.name}（{label}{'・短縮' if m.short else ''}）"
    sid = study.create_session(db, course=cid, mode="mock", title=title, items=[i["id"] for i in items],
                               config={"subject": sub.id, "title": title, "source": m.source, "short": m.short},
                               time_limit_sec=minutes * 60)
    return {"session_id": sid}


@router.get("/api/courses/{cid}/mock/options")
def mock_options(cid: str, request: Request):
    db, cat = ctx(request)
    course = get_course(cat, cid)
    out = []
    for s in course.subjects:
        if s.module != "mcq":
            continue
        pool = planner.servable(db, cat, course, s.id)
        exams = sorted({(i["exam"], i["exam_label"]) for i in pool}, reverse=True)
        full = [{"id": e, "label": l} for e, l in exams if sum(1 for i in pool if i["exam"] == e) >= s.questions]
        out.append({"id": s.id, "name": s.name, "legacy_name": s.legacy_name, "questions": s.questions,
                    "minutes": s.minutes, "exams": full, "available": len(pool)})
    return {"subjects": out, "exempt_a1": study.setting(db, cid, "a1_exempt", False),
            "mcq_subjects": planner.mcq_subjects(db, course)}
