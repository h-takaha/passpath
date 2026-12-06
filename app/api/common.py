"""資格に依存しない共通API: トップ、コースのダッシュボード、今日の学習、演習セッション、教材の表示、履歴。"""
from __future__ import annotations

from datetime import date, timedelta
from urllib.parse import quote

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import FileResponse, Response
from pydantic import BaseModel

from ..content.catalog import Catalog, Course
from ..content.render import render_png
from ..engine import analytics, planner, study
from ..engine.srs import today

router = APIRouter()


def ctx(request: Request):
    return request.app.state.db, request.app.state.catalog


def get_course(cat: Catalog, cid: str) -> Course:
    if cid not in cat.courses:
        raise HTTPException(404, "コースがありません")
    return cat.courses[cid]


def item_payload(cat: Catalog, course: Course, item: dict, state: dict | None = None, reveal: bool = False) -> dict:
    """画面に出す問題情報。公式情報には provenance='official' を付け、推定分類は 'estimated' と明示する。"""
    sub = course.subject_for_pool(item["pool"])
    d = {
        "id": item["id"], "no": item["no"], "format": item["format"], "subject": sub.id if sub else None,
        "subject_name": sub.name if sub else "", "legacy_name": sub.legacy_name if sub else "",
        "exam": item["exam"], "exam_label": item["exam_label"], "part_label": item["part_label"],
        "citation": cat.citation(course, item),
        "question_source": cat.source_info(item["question_doc"]),
        "answer_source": cat.source_info(item["answer_doc"]),
        "comment_source": cat.source_info(item.get("comment_doc")),
        "ocr_text": item.get("ocr_text", ""),
        "ocr_engine": item.get("ocr_engine", "windows"),
        "field": item.get("field"), "field_name": item.get("field_name"), "topic": item.get("topic"),
        "field_provenance": item.get("field_provenance"),
        "verified": item["verified"], "issues": item.get("issues", []),
        "provenance": item.get("provenance", "official"),
        "state": {k: state[k] for k in ("attempts", "wrong", "favorite", "retry", "due_on", "last_correct", "step")
                  if k in state} if state else None,
        # 生成問題の通報（通報した時点の中身のままなら出題から外れている）
        "reported": bool(state and state.get("reported") and state["reported"] == (item.get("review") or {}).get("sha256")),
    }
    if item["format"] == "mcq4":
        d["choices"] = ["ア", "イ", "ウ", "エ"]
        d["image"] = f"/api/img/{item['id']}.png"
        if reveal:
            d["answer"] = item["answer"]
    elif item["format"] == "mcqx":
        # 生成問題: 本文テキスト。正答・選択肢ごとの判断・根拠は回答後に出す
        d["stem"] = item["stem"]
        d["choices"] = [c["key"] for c in item["choices"]]
        d["choice_texts"] = {c["key"]: c["text"] for c in item["choices"]}
        d["select"] = item["select"]
        d["task"] = item["task"]
        d["generated"] = item["generated"]
        d["review"] = item.get("review")
        if reveal:
            d["answer"] = item["answer"]
            d["rationale"] = item.get("rationale", [])
            d["sources"] = item["sources"]
    else:
        d["pages"] = [f"/api/img/{item['id']}/page/{k}.png" for k in range(len(item["pages"]))]
        d["intent"] = item["intent"]
        d["comment"] = item.get("comment", "")
        d["comment_common"] = item.get("comment_common", "")
        # 回答欄に並べる設問（原本の切り抜き）。キーは設問の番号（B-1: 1, 2, …／B-2: ア, イ, ウ）
        d["setsumon_images"] = {k: f"/api/img/{item['id']}/setsumon/{quote(k)}.png"
                                for k in item.get("setsumon_regions") or {}}
        if item["format"] == "written":
            d["fields"] = [{"key": f"{f['setsumon']}{f['sub']}", "setsumon": f["setsumon"], "sub": f["sub"],
                            "limit": f.get("limit"), **({"answer": f["answer"]} if reveal else {})} for f in item["fields"]]
            d["limits_note"] = item.get("limits_note")
            d["answer_image"] = f"/api/img/{item['id']}/answer.png"
        else:
            d["limits"] = item.get("limits", {})
    return d


# --- トップとコース ----------------------------------------------------------------------
@router.get("/api/home")
def home(request: Request):
    db, cat = ctx(request)
    on = today()
    cards = []
    for course in cat.courses.values():
        prog = analytics.subject_progress(db, cat, course)
        mcq = [p for p in prog if p["module"] == "mcq"]
        pool = sum(p["pool"] for p in mcq)
        mastered = sum(p["mastered"] for p in mcq)
        seen = sum(p["seen"] for p in mcq)
        times = analytics.study_time(db, course.id, days=7)
        plan = planner.build_plan(db, cat, course, 15, on)
        sessions = study.open_sessions(db, course.id)
        cards.append({
            "id": course.id, "name": course.name, "short_name": course.short_name, "provider": course.provider,
            "edition_note": course.edition_note,
            "progress": {"pool": pool, "seen": seen, "mastered": mastered, "due": sum(p["due"] for p in mcq),
                         "subjects": prog},
            "minutes_7d": sum(t["minutes"] for t in times), "days_7d": times,
            "last_studied": analytics.last_studied(db, course.id), "streak": analytics.streak(db, course.id),
            "next": plan["blocks"][0]["title"] if plan["blocks"] else None, "focus": plan["focus"],
            "days_to": plan["days_to"],
            "resume": _resume_info(sessions[0], cat) if sessions else None,
        })
    total = analytics.study_time(db, None, days=14)
    return {"today": on.isoformat(), "courses": cards, "study_time": total, "streak": analytics.streak(db)}


def _resume_info(s: dict, cat: Catalog) -> dict:
    return {"session_id": s["id"], "mode": s["mode"], "title": s["title"], "cursor": s["cursor"],
            "total": len(s["items"]), "updated_at": s["updated_at"]}


@router.get("/api/courses/{cid}")
def course_detail(cid: str, request: Request):
    db, cat = ctx(request)
    course = get_course(cat, cid)
    sessions = study.open_sessions(db, cid)
    return {
        "course": course.to_dict(),
        "dashboard": analytics.dashboard(db, cat, course),
        "resume": [_resume_info(s, cat) for s in sessions],
        "settings": {"a1_exempt": study.setting(db, cid, "a1_exempt", False)},
        "today": today().isoformat(),
    }


class SettingIn(BaseModel):
    key: str
    value: bool | str | int | None


@router.put("/api/courses/{cid}/settings")
def put_setting(cid: str, s: SettingIn, request: Request):
    db, cat = ctx(request)
    get_course(cat, cid)
    if s.key not in ("a1_exempt",):
        raise HTTPException(400, "unknown setting")
    study.set_setting(db, cid, s.key, s.value)
    return {"ok": True}


@router.get("/api/courses/{cid}/plan")
def get_plan(cid: str, request: Request, minutes: int = 15):
    db, cat = ctx(request)
    course = get_course(cat, cid)
    plan = planner.build_plan(db, cat, course, minutes)
    for b in plan["blocks"]:
        for it in b.get("items", []):
            i = cat.items[it["item_id"]]
            it["label"] = f"{i['exam_label']} {i['part_label']} 問{i['no']}"
            it["topic"] = i.get("topic")
    return plan


class PlanStart(BaseModel):
    minutes: int


@router.post("/api/courses/{cid}/plan/start")
def start_plan(cid: str, p: PlanStart, request: Request):
    db, cat = ctx(request)
    course = get_course(cat, cid)
    plan = planner.build_plan(db, cat, course, p.minutes)
    block = next((b for b in plan["blocks"] if b["kind"] == "mcq"), None)
    if not block:
        what = "図解生成済みの未回答問題" if course.require_infographic else "未回答の問題"
        raise HTTPException(400, f"{what}がありません。復習は「演習」から選べます。")
    sid = study.create_session(db, course=cid, mode="today", title=f"今日の学習（{plan['minutes']}分）",
                               items=[i["item_id"] for i in block["items"]],
                               reasons={i["item_id"]: i["reason"] for i in block["items"]},
                               config={"minutes": plan["minutes"], "followup": [b for b in plan["blocks"] if b["kind"] != "mcq"]})
    return {"session_id": sid}


# --- 演習の出題条件 ------------------------------------------------------------------------
STATUS_LABELS = {
    "unseen": "未回答", "wrong": "直近で間違えた", "unsure": "正解したが自信なし", "past_wrong": "過去に間違えた",
    "weak": "苦手分野", "stale": "長期間復習していない", "due": "復習期限が来た", "favorite": "お気に入り",
    "retry": "後で解く", "all": "すべて",
}


def filter_items(db, cat: Catalog, course: Course, subject: str | None, status: str, exam: str | None,
                 field: str | None) -> list[dict]:
    subjects = [subject] if subject else planner.mcq_subjects(db, course)
    items = [i for s in subjects for i in planner.servable(db, cat, course, s)]
    if exam:
        items = [i for i in items if i["exam"] == exam]
    if field:
        items = [i for i in items if i.get("field") == field]
    states = study.item_states(db, course.id)
    on = today()
    weak = {f["field"] for f in analytics.field_stats(db, cat, course, subjects) if f["weak"]}

    def ok(i):
        s = states.get(i["id"]) or {}
        att = s.get("attempts", 0)
        if status == "unseen":
            return not att
        if status == "wrong":
            return att and s.get("last_correct") == 0
        if status == "unsure":
            return att and s.get("last_correct") == 1 and (s.get("last_confidence") or 2) <= 1
        if status == "past_wrong":
            return s.get("wrong", 0) > 0
        if status == "weak":
            return i.get("field") in weak
        if status == "stale":
            return att and s.get("last_at") and date.fromisoformat(s["last_at"][:10]) <= on - timedelta(days=21)
        if status == "due":
            return att and s.get("due_on") and s["due_on"] <= on.isoformat()
        if status == "favorite":
            return s.get("favorite")
        if status == "retry":
            return s.get("retry")
        return True
    return [i for i in items if ok(i)]


@router.get("/api/courses/{cid}/practice/options")
def practice_options(cid: str, request: Request, subject: str | None = None, exam: str | None = None,
                     field: str | None = None):
    db, cat = ctx(request)
    course = get_course(cat, cid)
    counts = {k: len(filter_items(db, cat, course, subject, k, exam, field)) for k in STATUS_LABELS}
    mcq_subs = [s for s in course.subjects if s.module == "mcq"]
    subjects = [subject] if subject else [s.id for s in mcq_subs]
    items = [i for s in subjects for i in cat.subject_items(course, s)]
    exams = sorted({(i["exam"], i["exam_label"]) for i in items}, reverse=True)
    tax = cat.fields.get(course.taxonomy or "", {})
    fields = sorted({i["field"] for i in items if i.get("field")})
    return {"statuses": [{"id": k, "label": v, "count": counts[k]} for k, v in STATUS_LABELS.items()],
            "subjects": [{"id": s.id, "name": s.name, "legacy_name": s.legacy_name} for s in mcq_subs],
            "exams": [{"id": e, "label": l} for e, l in exams],
            "fields": [{"id": f, "name": tax.get(f, {}).get("name", f)} for f in fields]}


class PracticeIn(BaseModel):
    subject: str | None = None
    status: str = "all"
    exam: str | None = None
    field: str | None = None
    count: int = 10
    order: str = "random"  # random | number


@router.post("/api/courses/{cid}/practice")
def start_practice(cid: str, p: PracticeIn, request: Request):
    import random
    db, cat = ctx(request)
    course = get_course(cat, cid)
    items = filter_items(db, cat, course, p.subject, p.status, p.exam, p.field)
    if not items:
        raise HTTPException(400, "条件に合う問題がありません")
    if p.order == "number":
        items.sort(key=lambda i: (-int(i["exam"][:4]), i["pool"], i["no"]))
    else:
        random.shuffle(items)
    items = items[: max(1, min(p.count, 100))]
    label = STATUS_LABELS.get(p.status, "")
    mcq_subs = [s for s in course.subjects if s.module == "mcq"]
    sub = course.subject(p.subject).name if p.subject else ("四択" if len(mcq_subs) != 1 else mcq_subs[0].name)
    sid = study.create_session(db, course=cid, mode="practice", title=f"{sub}・{label}（{len(items)}問）",
                               items=[i["id"] for i in items], config=p.model_dump())
    return {"session_id": sid}


# --- 教材の表示（原本PDFからの描画） ------------------------------------------------------
@router.get("/api/img/{item_id}.png")
def item_image(item_id: str, request: Request, dpi: int = 170):
    _, cat = ctx(request)
    item = cat.items.get(item_id)
    if not item or item["format"] != "mcq4":
        raise HTTPException(404)
    png = render_png(cat.doc(item["question_doc"]), item["regions"], dpi=max(72, min(dpi, 300)), trim=True)
    return Response(png, media_type="image/png", headers={"Cache-Control": "private, max-age=604800"})


@router.get("/api/img/{item_id}/page/{k}.png")
def item_page(item_id: str, k: int, request: Request, dpi: int = 150):
    _, cat = ctx(request)
    item = cat.items.get(item_id)
    if not item or item["format"] == "mcq4" or not (0 <= k < len(item["pages"])):
        raise HTTPException(404)
    doc = cat.doc(item["question_doc"])
    page = doc[item["pages"][k]]
    png = render_png(doc, [{"page": item["pages"][k], "rect": list(page.rect)}], dpi=max(72, min(dpi, 250)))
    return Response(png, media_type="image/png", headers={"Cache-Control": "private, max-age=604800"})


@router.get("/api/img/{item_id}/answer.png")
def item_answer_image(item_id: str, request: Request, dpi: int = 150):
    _, cat = ctx(request)
    item = cat.items.get(item_id)
    if not item or item["format"] != "written" or not item.get("answer_regions"):
        raise HTTPException(404)
    png = render_png(cat.doc(item["answer_doc"]), item["answer_regions"], dpi=max(72, min(dpi, 250)))
    return Response(png, media_type="image/png", headers={"Cache-Control": "private, max-age=604800"})


@router.get("/api/img/{item_id}/setsumon/{key}.png")
def item_setsumon_image(item_id: str, key: str, request: Request, dpi: int = 150):
    """設問1つ分の原本の切り抜き（記述・論述の回答欄に並べる）。"""
    _, cat = ctx(request)
    item = cat.items.get(item_id)
    regions = (item or {}).get("setsumon_regions") or {}
    if key not in regions:
        raise HTTPException(404)
    png = render_png(cat.doc(item["question_doc"]), regions[key], dpi=max(72, min(dpi, 250)), trim=True)
    return Response(png, media_type="image/png", headers={"Cache-Control": "private, max-age=604800"})


@router.get("/api/source/{doc_id}.pdf")
def source_pdf(doc_id: str, request: Request):
    _, cat = ctx(request)
    if doc_id not in cat.manifest:
        raise HTTPException(404)
    path = cat.sources_dir / f"{doc_id}.pdf"
    if not path.exists():
        raise HTTPException(404, "原本PDFが取得されていません")
    return FileResponse(path, media_type="application/pdf")


@router.get("/api/courses/{cid}/items/{item_id}")
def get_item(cid: str, item_id: str, request: Request, reveal: bool = False):
    db, cat = ctx(request)
    course = get_course(cat, cid)
    if item_id not in cat.items:
        raise HTTPException(404)
    st = study.item_states(db, cid).get(item_id)
    return item_payload(cat, course, cat.items[item_id], st, reveal=reveal)


class FlagIn(BaseModel):
    flag: str
    value: bool


@router.post("/api/courses/{cid}/items/{item_id}/flag")
def flag_item(cid: str, item_id: str, f: FlagIn, request: Request):
    db, cat = ctx(request)
    course = get_course(cat, cid)
    item = cat.items.get(item_id)
    if not item:
        raise HTTPException(404)
    sub = course.subject_for_pool(item["pool"])
    study.set_flag(db, cid, sub.id, item_id, f.flag, f.value)
    return {"ok": True}


class ReportIn(BaseModel):
    value: bool


@router.post("/api/courses/{cid}/items/{item_id}/report")
def report_item(cid: str, item_id: str, r: ReportIn, request: Request):
    """生成問題の「この問題はおかしい」。今の確認ハッシュの間は出題しない（理由は求めない）。"""
    db, cat = ctx(request)
    course = get_course(cat, cid)
    item = cat.items.get(item_id)
    if not item:
        raise HTTPException(404)
    if item.get("provenance") != "ai_generated":
        raise HTTPException(400, "通報できるのはAI生成の問題だけです")
    sub = course.subject_for_pool(item["pool"])
    study.set_reported(db, cid, sub.id, item_id, (item.get("review") or {}).get("sha256") if r.value else None)
    return {"ok": True, "reported": r.value}


# --- 履歴・全体 ----------------------------------------------------------------------------
@router.get("/api/courses/{cid}/history")
def history(cid: str, request: Request, limit: int = 100):
    db, cat = ctx(request)
    course = get_course(cat, cid)
    rows = db.q("SELECT * FROM attempts WHERE course=? ORDER BY id DESC LIMIT ?", (cid, min(limit, 500)))
    out = []
    for r in rows:
        it = cat.items.get(r["item_id"])
        out.append({**dict(r), "label": f"{it['exam_label']} {it['part_label']} 問{it['no']}" if it else r["item_id"],
                    "topic": (it or {}).get("topic"), "cause_label": study.CAUSES.get(r["cause"] or "", "")})
    written = [dict(r) for r in db.q("SELECT id, item_id, submitted_at, updated_at FROM written_answers WHERE course=? "
                                     "ORDER BY updated_at DESC LIMIT 30", (cid,))]
    essays = [dict(r) for r in db.q("SELECT id, item_id, stage, updated_at FROM essays WHERE course=? "
                                    "ORDER BY updated_at DESC LIMIT 30", (cid,))]
    for w in written + essays:
        it = cat.items.get(w["item_id"])
        w["label"] = f"{it['exam_label']} {it['part_label']} 問{it['no']}" if it else w["item_id"]
    return {"attempts": out, "written": written, "essays": essays, "subject_names": {s.id: s.name for s in course.subjects}}


@router.get("/api/content/report")
def content_report(request: Request):
    """教材検証: 年度・区分ごとの取込数、隔離した問題、出典台帳。"""
    _, cat = ctx(request)
    pools = []
    for pool, items in cat.pools.items():
        by_exam: dict[str, dict] = {}
        for i in items:
            e = by_exam.setdefault(i["exam"], {"exam": i["exam"], "exam_label": i["exam_label"], "part_label": i["part_label"],
                                                 "total": 0, "verified": 0, "inferred": 0, "unverified": []})
            e["total"] += 1
            e["verified"] += i["verified"]
            e["inferred"] += bool(i.get("issues")) and i["verified"]
            if not i["verified"]:
                e["unverified"].append({"id": i["id"], "issues": i.get("issues")})
        pools.append({"pool": pool, "exams": sorted(by_exam.values(), key=lambda e: e["exam"], reverse=True),
                      "classified": sum(1 for i in items if i.get("field"))})
    return {"pools": pools, "documents": len(cat.manifest),
            "manifest_sample": dict(list(cat.manifest.items())[:3])}
