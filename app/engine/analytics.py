"""弱点分析と進捗。量だけでなく「何ができるようになり、何がまだ弱いか」を出す。

根拠のない合格確率は出さない。表示するのは実測値（正答率・件数・模試の得点）と、
その計算条件（対象期間・最低試行数）だけ。
"""
from __future__ import annotations

from collections import defaultdict
from datetime import date, timedelta

from ..content.catalog import Catalog, Course
from ..db import Database
from .srs import MASTERED_STEP, today
from .study import CAUSES, item_states, local_day, setting

MIN_ATTEMPTS = 3       # 分野の正答率を評価する最低試行数
WEAK_THRESHOLD = 0.6   # これ未満を「苦手」
RECENT_DAYS = 14


def _attempts(db: Database, course: str, modes: tuple = ()) -> list[dict]:
    rows = db.q("SELECT * FROM attempts WHERE course=? ORDER BY id", (course,))
    return [dict(r) for r in rows if not modes or r["mode"] in modes]


def field_stats(db: Database, cat: Catalog, course: Course, subjects: list[str] | None = None) -> list[dict]:
    """分野ごとの正答率。各問の最新回答ではなく全回答で数える（繰り返し間違える分野を拾うため）。"""
    on = today()
    recent_from = on - timedelta(days=RECENT_DAYS)
    agg: dict[str, dict] = {}
    for a in _attempts(db, course.id):
        if subjects and a["subject"] not in subjects:
            continue
        it = cat.items.get(a["item_id"])
        if not it or "field" not in it:
            continue
        f = agg.setdefault(it["field"], {"field": it["field"], "name": it["field_name"], "group": it["field_group"],
                                         "n": 0, "ok": 0, "recent_n": 0, "recent_ok": 0, "prev_n": 0, "prev_ok": 0})
        f["n"] += 1
        f["ok"] += a["correct"]
        if local_day(a["created_at"]) >= recent_from:
            f["recent_n"] += 1
            f["recent_ok"] += a["correct"]
        else:
            f["prev_n"] += 1
            f["prev_ok"] += a["correct"]
    pool_total: dict[str, int] = defaultdict(int)
    for sid in subjects or [s.id for s in course.subjects if s.module == "mcq"]:
        for it in cat.subject_items(course, sid):
            if "field" in it:
                pool_total[it["field"]] += 1
    out = []
    for fid, f in agg.items():
        f["accuracy"] = f["ok"] / f["n"]
        f["recent_accuracy"] = f["recent_ok"] / f["recent_n"] if f["recent_n"] else None
        f["prev_accuracy"] = f["prev_ok"] / f["prev_n"] if f["prev_n"] else None
        f["improving"] = (f["recent_n"] >= MIN_ATTEMPTS and f["prev_n"] >= MIN_ATTEMPTS
                          and f["recent_accuracy"] - f["prev_accuracy"] >= 0.15)
        f["weak"] = f["n"] >= MIN_ATTEMPTS and f["accuracy"] < WEAK_THRESHOLD
        f["pool"] = pool_total.get(fid, 0)
        out.append(f)
    out.sort(key=lambda f: f["field"])
    return out


def subject_progress(db: Database, cat: Catalog, course: Course) -> list[dict]:
    states = item_states(db, course.id)
    attempts = _attempts(db, course.id)
    out = []
    for s in course.subjects:
        items = cat.subject_items(course, s.id)
        ids = {i["id"] for i in items}
        d = {"id": s.id, "name": s.name, "legacy_name": s.legacy_name, "module": s.module, "pool": len(items)}
        if s.module == "mcq":
            st = [states[i] for i in ids if i in states and states[i]["attempts"]]
            sub_att = [a for a in attempts if a["subject"] == s.id]
            last50 = sub_att[-50:]
            d.update({
                "seen": len(st),
                "mastered": sum(1 for x in st if x["step"] >= MASTERED_STEP and x["last_correct"]),
                "due": sum(1 for x in st if x["due_on"] and x["due_on"] <= today().isoformat()),
                "attempts": len(sub_att),
                "accuracy_recent": (sum(a["correct"] for a in last50) / len(last50)) if last50 else None,
                "recent_window": len(last50),
            })
        else:
            table = "written_answers" if s.module == "written" else "essays"
            done_col = "submitted_at IS NOT NULL" if s.module == "written" else "stage IN ('feedback','revise','done')"
            rows = db.q(f"SELECT item_id, {done_col} AS done FROM {table} WHERE course=?", (course.id,))
            d.update({"seen": len({r["item_id"] for r in rows if r["item_id"] in ids}),
                      "completed": len({r["item_id"] for r in rows if r["done"] and r["item_id"] in ids})})
        out.append(d)
    return out


def trouble_items(db: Database, cat: Catalog, course: Course, limit: int = 15) -> list[dict]:
    rows = db.q("SELECT * FROM item_state WHERE course=? AND wrong>=2 ORDER BY wrong DESC, last_at DESC LIMIT ?",
                (course.id, limit))
    out = []
    for r in rows:
        it = cat.items.get(r["item_id"])
        if it:
            out.append({"item_id": r["item_id"], "label": f"{it['exam_label']} {it['part_label']} 問{it['no']}",
                        "topic": it.get("topic", ""), "wrong": r["wrong"], "attempts": r["attempts"],
                        "last_correct": r["last_correct"]})
    return out


def cause_stats(db: Database, course: Course) -> list[dict]:
    rows = db.q("SELECT cause, COUNT(*) n FROM attempts WHERE course=? AND correct=0 AND cause IS NOT NULL GROUP BY cause",
                (course.id,))
    total = sum(r["n"] for r in rows)
    return [{"cause": r["cause"], "label": CAUSES.get(r["cause"], r["cause"]), "n": r["n"],
             "share": r["n"] / total} for r in sorted(rows, key=lambda r: -r["n"])]


def mock_history(db: Database, course: Course) -> list[dict]:
    rows = db.q("SELECT id, config, result, finished_at FROM sessions WHERE course=? AND mode='mock' AND result IS NOT NULL "
                "ORDER BY finished_at", (course.id,))
    import json
    out = []
    for r in rows:
        res = json.loads(r["result"])
        cfg = json.loads(r["config"])
        out.append({"session_id": r["id"], "subject": cfg.get("subject"), "title": cfg.get("title"),
                    "score": res.get("score"), "pass_score": res.get("pass_score"), "correct": res.get("correct"),
                    "total": res.get("total"), "finished_at": r["finished_at"]})
    return out


def study_time(db: Database, course: str | None, days: int = 14) -> list[dict]:
    start = today() - timedelta(days=days - 1)
    sql = "SELECT day, SUM(seconds) s FROM activity WHERE day>=?"
    args: list = [start.isoformat()]
    if course:
        sql += " AND course=?"
        args.append(course)
    by_day = {r["day"]: r["s"] for r in db.q(sql + " GROUP BY day", args)}
    return [{"day": (start + timedelta(days=i)).isoformat(),
             "minutes": round(by_day.get((start + timedelta(days=i)).isoformat(), 0) / 60)} for i in range(days)]


def last_studied(db: Database, course: str) -> str | None:
    r = db.one("SELECT MAX(day) d FROM activity WHERE course=?", (course,))
    return r["d"] if r and r["d"] else None


def streak(db: Database, course: str | None = None) -> int:
    sql = "SELECT DISTINCT day FROM activity WHERE seconds>0"
    args: tuple = ()
    if course:
        sql += " AND course=?"
        args = (course,)
    days = {date.fromisoformat(r["day"]) for r in db.q(sql, args)}
    n, d = 0, today()
    if d not in days:
        d -= timedelta(days=1)
    while d in days:
        n += 1
        d -= timedelta(days=1)
    return n


def dashboard(db: Database, cat: Catalog, course: Course) -> dict:
    mcq_subjects = [s.id for s in course.subjects if s.module == "mcq"]
    if setting(db, course.id, "a1_exempt", False):
        mcq_subjects = [s for s in mcq_subjects if s != "A1"]
    fields = field_stats(db, cat, course, mcq_subjects)
    # 分野がAIの推定分類か（IPA）、生成時に割り当てた出題範囲か（生成問題）
    items = [i for s in mcq_subjects for i in cat.subject_items(course, s, verified_only=False)]
    estimated = any(i.get("field_provenance", "estimated") != "generated" for i in items)
    return {
        "fields_estimated": estimated,
        "subjects": subject_progress(db, cat, course),
        "fields": fields,
        "weak_fields": sorted([f for f in fields if f["weak"]], key=lambda f: f["accuracy"])[:6],
        "improving_fields": [f for f in fields if f["improving"]],
        "trouble_items": trouble_items(db, cat, course),
        "causes": cause_stats(db, course),
        "mocks": mock_history(db, course),
        "study_time": study_time(db, course.id),
        "streak": streak(db, course.id),
        "criteria": {"min_attempts": MIN_ATTEMPTS, "weak_threshold": WEAK_THRESHOLD, "recent_days": RECENT_DAYS,
                     "mastered": f"{7}日以上空けて正解（SRS段階{MASTERED_STEP}以上）"},
    }
