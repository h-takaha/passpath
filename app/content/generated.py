"""生成プール（AI生成・確認済みの問題）の確認記録。

確認のハッシュは、学習者に見せる中身（問題文・選択肢・正答・選ぶ数・選択肢ごとの判断・根拠・出題範囲）から作る。
確認した後で中身が1文字でも変わるとハッシュが一致しなくなり、カタログはその問題を未確認として扱う
（IPAの切り抜き範囲のハッシュと同じ考え方。DESIGN.md「生成プール」）。
"""
from __future__ import annotations

import hashlib
import json

REVIEWED_KEYS = ("task", "stem", "choices", "answer", "select", "rationale", "sources")


def _answer_keys(answer) -> list[str]:
    keys = answer.split(",") if isinstance(answer, str) else list(answer)
    return sorted({k.strip() for k in keys if k.strip()})


def review_hash(item: dict) -> str:
    payload = {k: item.get(k) for k in REVIEWED_KEYS}
    payload["answer"] = _answer_keys(item.get("answer") or [])
    text = json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(text.encode("utf-8")).hexdigest()
