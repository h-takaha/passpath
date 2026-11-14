"""学習状態の記録（回答・SRS状態・学習時間・セッション）。資格・モジュールに依存しない共通部分。"""
from __future__ import annotations

import json
from datetime import date, datetime

from ..db import Database, now_iso
from .srs import JST, next_state, today

CAUSES = {
    "knowledge": "知識不足",
    "confusion": "用語の混同",
    "misread": "問題文の読み違い",
    "elimination": "消去法の判断ミス",
    "careless": "うっかり・計算ミス",
}


def setting(db: Database, course: str, key: str, default=None):
    r = db.one("SELECT value FROM settings WHERE course=? AND key=?", (course, key))
    return json.loads(r["value"]) if r else default


def set_setting(db: Database, course: str, key: str, value) -> None:
    with db.tx() as c:
        c.execute("INSERT INTO settings(course, key, value) VALUES (?,?,?) "
                  "ON CONFLICT(course, key) DO UPDATE SET value=excluded.value", (course, key, json.dumps(value)))


def add_activity(db: Database, course: str, kind: str, seconds: int, day: date | None = None) -> None:
    seconds = max(0, min(int(seconds), 3 * 3600))  # 放置で膨らまないよう1回3時間で打ち切る
    if not seconds:
        return
    d = (day or today()).isoformat()
    with db.tx() as c:
        c.execute("INSERT INTO activity(course, day, kind, seconds) VALUES (?,?,?,?) "
                  "ON CONFLICT(course, day, kind) DO UPDATE SET seconds=seconds+excluded.seconds",
                  (course, d, kind, seconds))


def record_attempt(db: Database, *, course: str, subject: str, item_id: str, mode: str, choice: str | None,
                   correct: bool, confidence: int | None, elapsed_ms: int | None, session_id: int | None = None,
                   update_srs: bool = True) -> dict:
    st = db.one("SELECT * FROM item_state WHERE course=? AND item_id=?", (course, item_id))
    step = st["step"] if st else 0
    new_step, due = next_state(step, correct, confidence)
    ts = now_iso()
    with db.tx() as c:
        cur = c.execute(
            "INSERT INTO attempts(course, subject, item_id, session_id, mode, choice, correct, confidence, elapsed_ms, created_at) "
            "VALUES (?,?,?,?,?,?,?,?,?,?)",
            (course, subject, item_id, session_id, mode, choice, int(correct), confidence, elapsed_ms, ts))
        attempt_id = cur.lastrowid
        if update_srs:
            c.execute(
                "INSERT INTO item_state(course, item_id, subject, step, due_on, last_at, last_correct, last_confidence, attempts, wrong) "
                "VALUES (?,?,?,?,?,?,?,?,1,?) "
                "ON CONFLICT(course, item_id) DO UPDATE SET step=excluded.step, due_on=excluded.due_on, last_at=excluded.last_at, "
                "last_correct=excluded.last_correct, last_confidence=excluded.last_confidence, attempts=attempts+1, "
                "wrong=wrong+excluded.wrong, retry=CASE WHEN excluded.last_correct=1 AND excluded.last_confidence>=2 THEN 0 ELSE retry END",
                (course, item_id, subject, new_step, due.isoformat(), ts, int(correct), confidence, int(not correct)))
    if elapsed_ms:
        add_activity(db, course, "mcq", elapsed_ms // 1000)
    return {"attempt_id": attempt_id, "step": new_step, "due_on": due.isoformat()}


def set_cause(db: Database, attempt_id: int, cause: str) -> None:
    if cause not in CAUSES:
        raise ValueError(cause)
    with db.tx() as c:
        c.execute("UPDATE attempts SET cause=? WHERE id=?", (cause, attempt_id))


def set_flag(db: Database, course: str, subject: str, item_id: str, flag: str, value: bool) -> None:
    if flag not in ("favorite", "retry"):
        raise ValueError(flag)
    with db.tx() as c:
        c.execute(f"INSERT INTO item_state(course, item_id, subject, {flag}) VALUES (?,?,?,?) "
                  f"ON CONFLICT(course, item_id) DO UPDATE SET {flag}=excluded.{flag}",
                  (course, item_id, subject, int(value)))


def set_reported(db: Database, course: str, subject: str, item_id: str, review_sha: str | None) -> None:
    """生成問題の通報。review_sha（通報した時点の確認ハッシュ）を保存し、None で取り消す。"""
    with db.tx() as c:
        c.execute("INSERT INTO item_state(course, item_id, subject, reported, reported_at) VALUES (?,?,?,?,?) "
                  "ON CONFLICT(course, item_id) DO UPDATE SET reported=excluded.reported, reported_at=excluded.reported_at",
                  (course, item_id, subject, review_sha, now_iso() if review_sha else None))


def reported_ids(db: Database, cat, course: str) -> set[str]:
    """通報された時点から中身が変わっていない（確認ハッシュが同じ）生成問題。出題しない。"""
    out = set()
    for r in db.q("SELECT item_id, reported FROM item_state WHERE course=? AND reported IS NOT NULL", (course,)):
        it = cat.items.get(r["item_id"])
        if it and (it.get("review") or {}).get("sha256") == r["reported"]:
            out.add(r["item_id"])
    return out


def item_states(db: Database, course: str) -> dict[str, dict]:
    return {r["item_id"]: dict(r) for r in db.q("SELECT * FROM item_state WHERE course=?", (course,))}


# --- セッション（演習・今日の学習・復習・模試。途中から再開できる） --------------------------------
def create_session(db: Database, *, course: str, mode: str, title: str, items: list[str], reasons: dict | None = None,
                   config: dict | None = None, time_limit_sec: int | None = None) -> int:
    ts = now_iso()
    with db.tx() as c:
        if mode != "mock":
            # 未完了の通常セッションは1つにまとめる（「続きから」が迷わないように）
            c.execute("UPDATE sessions SET finished_at=? WHERE course=? AND finished_at IS NULL AND mode!='mock'", (ts, course))
        cur = c.execute(
            "INSERT INTO sessions(course, mode, title, config, items, reasons, time_limit_sec, started_at, updated_at) "
            "VALUES (?,?,?,?,?,?,?,?,?)",
            (course, mode, title, json.dumps(config or {}, ensure_ascii=False), json.dumps(items),
             json.dumps(reasons or {}, ensure_ascii=False), time_limit_sec, ts, ts))
        return cur.lastrowid


def get_session(db: Database, sid: int) -> dict | None:
    r = db.one("SELECT * FROM sessions WHERE id=?", (sid,))
    if not r:
        return None
    d = dict(r)
    for k in ("config", "items", "reasons", "answers", "result"):
        d[k] = json.loads(d[k]) if d[k] else ({} if k != "items" else [])
    return d


def update_session(db: Database, sid: int, **fields) -> None:
    sets, args = [], []
    for k, v in fields.items():
        sets.append(f"{k}=?")
        args.append(json.dumps(v, ensure_ascii=False) if k in ("answers", "result", "items", "reasons") else v)
    sets.append("updated_at=?")
    args += [now_iso(), sid]
    with db.tx() as c:
        c.execute(f"UPDATE sessions SET {', '.join(sets)} WHERE id=?", args)


def open_sessions(db: Database, course: str | None = None) -> list[dict]:
    sql = "SELECT id FROM sessions WHERE finished_at IS NULL"
    args: tuple = ()
    if course:
        sql += " AND course=?"
        args = (course,)
    return [get_session(db, r["id"]) for r in db.q(sql + " ORDER BY updated_at DESC", args)]


def local_day(iso_ts: str) -> date:
    return datetime.fromisoformat(iso_ts).astimezone(JST).date()
