"""間隔反復（SRS）。正誤と自信度から次の復習日を決める。

- 不正解: 段階を0に戻し、翌日に復習
- 正解だが自信なし（1）: 段階は上げず、2日後に確認
- 正解・自信あり（2/3）: 段階を1つ（自信3で初回は2つ）上げ、間隔を伸ばす
復習日は日単位（Asia/Tokyo）で持つ。
"""
from __future__ import annotations

from datetime import date, datetime, timedelta, timezone

JST = timezone(timedelta(hours=9))
LADDER = [1, 3, 7, 16, 35, 80]  # 段階ごとの間隔（日）
MASTERED_STEP = 3  # 7日以上空けて正解できた段階を「定着」とみなす


def today() -> date:
    return datetime.now(JST).date()


def next_state(step: int, correct: bool, confidence: int | None, on: date | None = None) -> tuple[int, date]:
    on = on or today()
    conf = confidence or 2
    if not correct:
        return 0, on + timedelta(days=1)
    if conf <= 1:
        return step, on + timedelta(days=2)
    new_step = min(step + (2 if conf >= 3 and step == 0 else 1), len(LADDER))
    return new_step, on + timedelta(days=LADDER[new_step - 1])
