"""「今日の学習」: 使える時間に合わせて、今日やることを理由付きで組み立てる。

方針
- 図解生成済みの未回答を新しい年度から一通り解く。足りない場合は問数を減らす。
- 試験日（コース定義の実施期間）で重みを変える。A群の試験期間が終わるまでは四択を厚く、
  その後は記述・論述（B群）を中心にする。
- 記述・論述は、途中の答案があればその続き、無ければ新しい年度の未着手を選ぶ。
各項目には「なぜ今これか」を付ける。
"""
from __future__ import annotations

from datetime import date

from ..ai.saved_images import ready_item_ids
from ..content.catalog import Catalog, Course
from ..db import Database
from .srs import today
from .study import item_states, reported_ids, setting

MCQ_MINUTES = 2.0  # 1問あたり（解く＋解説を読む）
BUDGETS = {
    # minutes: (四択の問数, B群タスクの有無) を phase ごとに
    5: {"A": (3, None), "B": (3, None)},
    15: {"A": (8, None), "B": (5, "b_short")},
    30: {"A": (15, None), "B": (5, "b_mid")},
    60: {"A": (25, "b_mid"), "B": (10, "b_long")},
}


def has_b(course: Course) -> bool:
    """記述・論述（B群）の科目があるか。択一だけのコースは常に択一中心にする。"""
    return any(s.module in ("written", "essay") for s in course.subjects)


def phase(course: Course, on: date) -> str:
    """A群の実施期間が終わるまでは 'A'、その後は 'B'。記述・論述の無いコースは常に 'A'。
    試験期間が未定（exam_windows が空）のコースは、先に受けるA群に向けて 'A' とする。"""
    if not has_b(course):
        return "A"
    a = next((w for w in course.exam_windows if w["group"] == "A"), None)
    if not a or on <= date.fromisoformat(a["end"]):
        return "A"
    return "B"


def mcq_subjects(db: Database, course: Course) -> list[str]:
    subs = [s.id for s in course.subjects if s.module == "mcq"]
    if setting(db, course.id, "a1_exempt", False):
        subs = [s for s in subs if s != "A1"]
    return subs


def servable(db: Database, cat: Catalog, course: Course, sid: str) -> list[dict]:
    """出題してよい問題: 確認済み（verified）で、通報されていないもの。"""
    reported = reported_ids(db, cat, course.id)
    return [i for i in cat.subject_items(course, sid) if i["id"] not in reported]


def select_mcq(db: Database, cat: Catalog, course: Course, n: int, subjects: list[str], on: date | None = None) -> list[tuple[str, str]]:
    """(item_id, 理由) を n 件返す。"""
    on = on or today()
    states = item_states(db, course.id)
    pool = [i for s in subjects for i in servable(db, cat, course, s)]
    chosen: list[tuple[str, str]] = []
    taken: set[str] = set()

    def take(item_id: str, reason: str) -> None:
        if item_id not in taken and len(chosen) < n:
            chosen.append((item_id, reason))
            taken.add(item_id)

    # まだ回答していない問題だけ。IPAのコースは図解（通常／小学生向け）の画像が保存された問題に限る。
    need_image = course.require_infographic
    ready = ready_item_ids(db) if need_image else set()
    answered = {r["item_id"] for r in db.q("SELECT DISTINCT item_id FROM attempts WHERE course=?", (course.id,))}
    unseen = [i for i in pool if (i["id"] in ready or not need_image) and i["id"] not in answered
              and not (states.get(i["id"]) or {}).get("attempts")]
    def new_key(i):
        return (-int(i["exam"][:4]), i["pool"], i["no"])
    subject_ids = {s: {i["id"] for i in servable(db, cat, course, s)} for s in subjects}
    per_subject = {s: sorted([i for i in unseen if i["id"] not in taken and i["id"] in subject_ids[s]], key=new_key)
                   for s in subjects}
    weights = {"A2": 2, "A1": 1}  # 区分固有のA-2を、高度共通のA-1より多めに
    while len(chosen) < n and any(per_subject.values()):
        for s in sorted(subjects, key=lambda s: -weights.get(s, 1)):
            for _ in range(weights.get(s, 1)):
                if per_subject[s] and len(chosen) < n:
                    i = per_subject[s].pop(0)
                    take(i["id"], f"未回答: 図解生成済み・{i['exam_label']} {i['part_label']}" if need_image
                         else f"未回答: {i.get('field_name') or i['part_label']}")
    return chosen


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
                       "title": f"{'四択' if has_b(course) else '問題'} {len(picks)}問（{'・'.join(course.subject(s).name for s in subjects)}）",
                       "require_infographic": course.require_infographic,
                       "items": [{"item_id": i, "reason": r} for i, r in picks]})
    if b_size:
        t = _b_task(db, cat, course, b_size)
        if t:
            blocks.append(t)
    a = next((w for w in course.exam_windows if w["group"] == "A"), None)
    b = next((w for w in course.exam_windows if w["group"] == "B"), None)
    if not has_b(course):
        focus = "未回答の問題から出題します。復習は「演習」で選べます。"
    else:
        focus = ("試験期間が未定のため、四択を中心にします" if not a
                 else "科目A群の試験期間までは四択を中心にします" if ph == "A"
                 else "科目B群に向けて記述・論述を中心にします")
        focus += ("。四択は図解生成済み・未回答の問題から出題します。" if course.require_infographic
                  else "。四択は未回答の問題から出題します。") + "復習は「演習」で選べます。"
    return {
        "minutes": minutes, "phase": ph, "focus": focus, "blocks": blocks, "require_infographic": course.require_infographic,
        "windows": {"A": a, "B": b},
        "days_to": {g: (date.fromisoformat(w["start"]) - on).days for g, w in (("A", a), ("B", b)) if w},
    }
