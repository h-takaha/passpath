"""AIへの質問をジョブとして実行する（応答に数十秒かかるため、画面はポーリングで待つ）。

会話はスレッド単位で保存し、全ての応答に provider / model / 生成時刻を残す。応答は常に「AI生成」として扱う。
"""
from __future__ import annotations

import json
import re
import threading
from concurrent.futures import ThreadPoolExecutor

from ..content.catalog import Catalog
from ..db import Database, now_iso
from .prompts import SYSTEM, build_context
from .providers import ProviderError, get_provider

_executor = ThreadPoolExecutor(max_workers=2, thread_name_prefix="ai")
_lock = threading.Lock()


def recover(db: Database) -> None:
    with db.tx() as c:
        c.execute("UPDATE ai_messages SET status='error', error='サーバー再起動で中断されました。もう一度質問してください。', "
                  "finished_at=? WHERE status='pending'", (now_iso(),))


def thread_messages(db: Database, thread: str) -> list[dict]:
    return [dict(r) for r in db.q("SELECT * FROM ai_messages WHERE thread=? ORDER BY id", (thread,))]


def ask(db: Database, cat: Catalog, *, thread: str, course_id: str, item_id: str | None, kind: str, text: str,
        provider: str = "local", display: str | None = None, essay_id: int | None = None, meta: dict | None = None) -> dict:
    ts = now_iso()
    with db.tx() as c:
        c.execute("INSERT INTO ai_messages(thread, course, item_id, role, kind, content, status, created_at, finished_at) "
                  "VALUES (?,?,?,?,?,?,?,?,?)",
                  (thread, course_id, item_id, "user", kind, json.dumps({"text": text, "display": display or text},
                                                                        ensure_ascii=False), "done", ts, ts))
        cur = c.execute("INSERT INTO ai_messages(thread, course, item_id, role, kind, provider, status, created_at) "
                        "VALUES (?,?,?,?,?,?,?,?)", (thread, course_id, item_id, "assistant", kind, provider, "pending", ts))
        mid = cur.lastrowid
    _executor.submit(_run, db, cat, mid, thread, course_id, item_id, kind, provider, essay_id, meta or {})
    return {"message_id": mid}


def _run(db: Database, cat: Catalog, mid: int, thread: str, course_id: str, item_id: str | None, kind: str,
         provider_name: str, essay_id: int | None, meta: dict) -> None:
    try:
        course = cat.courses[course_id]
        item = cat.items.get(item_id) if item_id else None
        essay = None
        if essay_id:
            r = db.one("SELECT * FROM essays WHERE id=?", (essay_id,))
            if r:
                essay = {k: (json.loads(r[k]) if k in ("analysis", "experience_ids", "outline", "body") else r[k])
                         for k in r.keys()}
        context, images = build_context(kind, cat, course, item, db, essay)
        history = [m for m in thread_messages(db, thread) if m["status"] == "done" and m["id"] < mid]
        msgs = []
        for m in history:
            if m["role"] == "user":
                msgs.append({"role": "user", "content": json.loads(m["content"])["text"]})
            else:
                msgs.append({"role": "assistant", "content": m["content"]})
        if msgs and context:
            msgs[0]["content"] = f"{context}\n\n---\n{msgs[0]['content']}"
        provider = get_provider(provider_name)
        result = provider.generate(SYSTEM, msgs, images)
        content = result.text
        if kind == "experience" and meta.get("valid_ids") is not None:
            content = _validate_suggestions(content, set(meta["valid_ids"]))
        with db.tx() as c:
            c.execute("UPDATE ai_messages SET content=?, provider=?, model=?, status='done', finished_at=? WHERE id=?",
                      (content, result.provider, result.model, now_iso(), mid))
    except (ProviderError, Exception) as e:  # noqa: BLE001 — 失敗は画面に表示して再試行できるようにする
        with db.tx() as c:
            c.execute("UPDATE ai_messages SET status='error', error=?, finished_at=? WHERE id=?",
                      (str(e)[:800], now_iso(), mid))


def _validate_suggestions(text: str, valid_ids: set[int]) -> str:
    """経験の提案は、登録済みIDのものだけを残す（AIが架空の経験を作っても表示しない）。"""
    m = re.search(r"\{.*\}", text, re.S)
    try:
        data = json.loads(m.group(0)) if m else {}
    except json.JSONDecodeError:
        data = {}
    kept, dropped = [], 0
    for s in data.get("suggestions", []):
        try:
            sid = int(str(s.get("id")).lstrip("#"))
        except (TypeError, ValueError):
            dropped += 1
            continue
        if sid in valid_ids:
            s["id"] = sid
            kept.append(s)
        else:
            dropped += 1
    order = {"高": 0, "中": 1, "低": 2}
    kept.sort(key=lambda s: order.get(s.get("fit"), 3))
    return json.dumps({"suggestions": kept, "dropped_unknown": dropped, "raw_ok": bool(data)}, ensure_ascii=False)
