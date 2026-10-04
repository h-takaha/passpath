"""「今日の学習」: 使える時間に合わせて、今日やることを理由付きで組み立てる。

方針
- 期限が来た復習 → 「後で解く」 → 苦手分野の未着手 → 新しい年度の未着手、の順で四択を選ぶ。
- 試験日（コース定義の実施期間）で重みを変える。A群の試験期間が終わるまでは四択を厚く、
  その後は記述・論述（B群）を中心にする。
- 記述・論述は、途中の答案があればその続き、無ければ新しい年度の未着手を選ぶ。
各項目には「なぜ今これか」を付ける。
"""
from __future__ import annotations

import random
from datetime import date

from ..content.catalog import Catalog, Course
from ..db import Database
from .analytics import field_stats
from .srs import today
from .study import item_states, setting

MCQ_MINUTES = 2.0  # 1問あたり（解く＋解説を読む）
BUDGETS = {
    # minutes: (四択の問数, B群タスクの有無) を phase ごとに
    5: {"A": (3, None), "B": (3, None)},
    15: {"A": (8, None), "B": (5, "b_short")},
    30: {"A": (15, None), "B": (5, "b_mid")},
    60: {"A": (25, "b_mid"), "B": (10, "b_long")},
}


def phase(course: Course, on: date) -> str:
    """A群の実施期間が終わるまでは 'A'、その後は 'B'。"""
    a = next((w for w in course.exam_windows if w["group"] == "A"), None)
    if a and on <= date.fromisoformat(a["end"]):
        return "A"
    return "B"


def mcq_subjects(db: Database, course: Course) -> list[str]:
    subs = [s.id for s in course.subjects if s.module == "mcq"]
    if setting(db, course.id, "a1_exempt", False):
        subs = [s for s in subs if s != "A1"]
    return subs


def select_mcq(db: Database, cat: Catalog, course: Course, n: int, subjects: list[str], on: date | None = None,
               seed: int | None = None) -> list[tuple[str, str]]:
    """(item_id, 理由) を n 件返す。"""
    on = on or today()
    rnd = random.Random(seed if seed is not None else on.toordinal())
    states = item_states(db, course.id)
    pool = [i for s in subjects for i in cat.subject_items(course, s)]
    by_id = {i["id"]: i for i in pool}
    chosen: list[tuple[str, str]] = []
    taken: set[str] = set()

    def take(item_id: str, reason: str) -> None:
        if item_id not in taken and len(chosen) < n:
            chosen.append((item_id, reason))
            taken.add(item_id)

    # 1) 期限が来た復習（誤答回数が多い順）
    due = [s for s in states.values() if s["item_id"] in by_id and s["due_on"] and s["due_on"] <= on.isoformat()
           and s["attempts"]]
    due.sort(key=lambda s: (-(1 - (s["last_correct"] or 0)), -s["wrong"], s["due_on"]))
    for s in due[: max(1, round(n * 0.6))]:
        days = (on - date.fromisoformat(s["last_at"][:10])).days
        if not s["last_correct"]:
            why = f"復習: {days}日前に不正解"
        elif (s["last_confidence"] or 2) <= 1:
            why = f"復習: {days}日前に正解したが自信なし"
        else:
            why = f"復習: 前回から{days}日（忘れる前に確認）"
        take(s["item_id"], why)
    # 2) 後で解く
    for s in states.values():
        if s["retry"] and s["item_id"] in by_id:
            take(s["item_id"], "「後で解く」に登録した問題")
    # 3) 苦手分野の未着手
    unseen = [i for i in pool if not (states.get(i["id"]) or {}).get("attempts")]
    weak = [f for f in field_stats(db, cat, course, subjects) if f["weak"]]
    weak.sort(key=lambda f: f["accuracy"])
    for f in weak[:3]:
        cands = [i for i in unseen if i.get("field") == f["field"] and i["id"] not in taken]
        rnd.shuffle(cands)
        for i in cands[: max(1, round(n * 0.15))]:
            take(i["id"], f"苦手分野: {f['name']}（正答率{round(f['accuracy'] * 100)}%）")
    # 4) 未着手（新しい年度から。A-2をA-1より多めに）
    def new_key(i):
        return (-int(i["exam"][:4]), i["pool"], i["no"])
    subject_ids = {s: {i["id"] for i in cat.subject_items(course, s)} for s in subjects}
    per_subject = {s: sorted([i for i in unseen if i["id"] not in taken and i["id"] in subject_ids[s]], key=new_key)
                   for s in subjects}
    weights = {"A2": 2, "A1": 1}  # 区分固有のA-2を、高度共通のA-1より多めに
    while len(chosen) < n and any(per_subject.values()):
        for s in sorted(subjects, key=lambda s: -weights.get(s, 1)):
            for _ in range(weights.get(s, 1)):
                if per_subject[s] and len(chosen) < n:
                    i = per_subject[s].pop(0)
                    take(i["id"], f"未着手: {i['exam_label']} {i['part_label']}")
    # 5) まだ足りなければ、最後に解いてから時間が経った問題
    if len(chosen) < n:
        stale = sorted([s for s in states.values() if s["item_id"] in by_id and s["attempts"]],
                       key=lambda s: s["last_at"] or "")
        for s in stale:
            take(s["item_id"], "しばらく解いていない問題")
    # 復習と新規が偏らないよう混ぜる（先頭は復習から）
    reviews = [c for c in chosen if c[1].startswith("復習")]
    others = [c for c in chosen if not c[1].startswith("復習")]
    mixed: list[tuple[str, str]] = []
    while reviews or others:
        if reviews:
            mixed.append(reviews.pop(0))
        if others:
            mixed.append(others.pop(0))
    return mixed


def _b_task(db: Database, cat: Catalog, course: Course, size: str) -> dict | None:
    """記述・論述のタスク。途中の答案を優先し、無ければ新しい年度の未着手を選ぶ。"""
    wsub = next((s for s in course.subjects if s.module == "written"), None)
    esub = next((s for s in course.subjects if s.module == "essay"), None)
    tasks = []
    if esub:
        draft = db.one("SELECT * FROM essays WHERE course=? AND stage NOT IN ('done') ORDER BY updated_at DESC LIMIT 1",
                       (course.id,))
        if draft and draft["item_id"] in cat.items:
            it = cat.items[draft["item_id"]]
            tasks.append({"kind": "essay", "item_id": it["id"], "essay_id": draft["id"], "minutes": 30,
                          "title": f"{esub.name} 論述の続き（{it['exam_label']} 問{it['no']}）",
                          "reason": "途中の論述があるため、続きから"})
    if wsub:
        draft = db.one("SELECT * FROM written_answers WHERE course=? AND submitted_at IS NULL ORDER BY updated_at DESC LIMIT 1",
                       (course.id,))
        if draft and draft["item_id"] in cat.items:
            it = cat.items[draft["item_id"]]
            tasks.append({"kind": "written", "item_id": it["id"], "minutes": 45,
                          "title": f"{wsub.name} 記述の続き（{it['exam_label']} 問{it['no']}）",
                          "reason": "途中の答案があるため、続きから"})
    if not tasks:
        done_w = {r["item_id"] for r in db.q("SELECT item_id FROM written_answers WHERE course=?", (course.id,))}
        done_e = {r["item_id"] for r in db.q("SELECT item_id FROM essays WHERE course=?", (course.id,))}
        has_exp = "st_experience" in course.extensions and db.one("SELECT 1 FROM st_experiences LIMIT 1")
        if esub and "st_experience" in course.extensions and not has_exp:
            tasks.append({"kind": "experience", "minutes": 15, "title": "実務経験を1件ストックする",
                          "reason": f"{esub.name}は自分の経験を基に書く。先にネタ帳を作ると論述が速くなる"})
        if wsub:
            nxt = next((i for i in cat.subject_items(course, wsub.id) if i["id"] not in done_w), None)
            if nxt:
                tasks.append({"kind": "written", "item_id": nxt["id"], "minutes": 45,
                              "title": f"{wsub.name} {nxt['exam_label']} 問{nxt['no']}",
                              "reason": "未着手の記述問題（新しい年度から）"})
        if esub:
            nxt = next((i for i in cat.subject_items(course, esub.id) if i["id"] not in done_e), None)
            if nxt:
                tasks.append({"kind": "essay", "item_id": nxt["id"], "minutes": 30 if size != "b_long" else 120,
                              "title": f"{esub.name} {nxt['exam_label']} 問{nxt['no']}（{'構成まで' if size != 'b_long' else '本番形式'}）",
                              "reason": "未着手の論述テーマ（新しい年度から）"})
    if not tasks:
        return None
    if size == "b_short":
        short = [t for t in tasks if t["minutes"] <= 30] or tasks
        return short[0]
    return tasks[0]


def build_plan(db: Database, cat: Catalog, course: Course, minutes: int, on: date | None = None) -> dict:
    on = on or today()
    minutes = min(BUDGETS, key=lambda m: abs(m - minutes))
    ph = phase(course, on)
    n_mcq, b_size = BUDGETS[minutes][ph]
    subjects = mcq_subjects(db, course)
    blocks = []
    picks = select_mcq(db, cat, course, n_mcq, subjects, on) if n_mcq else []
    if picks:
        blocks.append({"kind": "mcq", "minutes": round(len(picks) * MCQ_MINUTES),
                       "title": f"四択 {len(picks)}問（{'・'.join(course.subject(s).name for s in subjects)}）",
                       "items": [{"item_id": i, "reason": r} for i, r in picks]})
    if b_size:
        t = _b_task(db, cat, course, b_size)
        if t:
            blocks.append(t)
    a = next((w for w in course.exam_windows if w["group"] == "A"), None)
    b = next((w for w in course.exam_windows if w["group"] == "B"), None)
    focus = ("科目A群の試験期間までは四択の演習と復習を中心にします" if ph == "A"
             else "科目B群に向けて記述・論述を中心にし、四択は復習で維持します")
    return {
        "minutes": minutes, "phase": ph, "focus": focus, "blocks": blocks,
        "windows": {"A": a, "B": b},
        "days_to": {g: (date.fromisoformat(w["start"]) - on).days for g, w in (("A", a), ("B", b)) if w},
    }
