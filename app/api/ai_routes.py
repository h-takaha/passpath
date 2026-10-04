"""AI家庭教師のAPI。四択の解説・追加質問、記述・論述の会話を同じ仕組みで扱う。"""
from __future__ import annotations

import json

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel

from ..ai import service as ai
from ..ai.prompts import QUICK_PROMPTS, mcq_explain_prompt
from ..ai.providers import PROVIDERS
from .common import ctx, get_course

router = APIRouter()


class AskIn(BaseModel):
    course: str
    item_id: str | None = None
    kind: str = "mcq"          # mcq | written | essay
    thread: str | None = None
    text: str | None = None
    quick: str | None = None   # explain | simpler | example | ...
    provider: str = "local"
    essay_id: int | None = None


@router.post("/api/ai/ask")
def ask(a: AskIn, request: Request):
    db, cat = ctx(request)
    course = get_course(cat, a.course)
    item = cat.items.get(a.item_id) if a.item_id else None
    if a.item_id and not item:
        raise HTTPException(404)
    if a.provider not in PROVIDERS:
        raise HTTPException(400, "unknown provider")
    thread = a.thread or f"{a.course}:{a.item_id}:{a.kind}"
    if a.quick == "explain" and item:
        text, display = mcq_explain_prompt(item, db, course), "この問題を解説してください"
    elif a.quick:
        if a.quick not in QUICK_PROMPTS:
            raise HTTPException(400)
        text = display = QUICK_PROMPTS[a.quick]
    elif a.text and a.text.strip():
        text = display = a.text.strip()[:4000]
    else:
        raise HTTPException(400, "質問を入力してください")
    r = ai.ask(db, cat, thread=thread, course_id=a.course, item_id=a.item_id, kind=a.kind, text=text,
               provider=a.provider, display=display, essay_id=a.essay_id)
    return {**r, "thread": thread}


@router.get("/api/ai/thread")
def get_thread(thread: str, request: Request):
    db, _ = ctx(request)
    out = []
    for m in ai.thread_messages(db, thread):
        if m["role"] == "user":
            c = json.loads(m["content"])
            out.append({"id": m["id"], "role": "user", "text": c.get("display") or c.get("text"), "created_at": m["created_at"]})
        else:
            out.append({"id": m["id"], "role": "assistant", "text": m["content"], "status": m["status"],
                        "error": m["error"], "provider": m["provider"], "model": m["model"], "kind": m["kind"],
                        "created_at": m["created_at"], "finished_at": m["finished_at"], "provenance": "ai"})
    return {"thread": thread, "messages": out}


@router.get("/api/ai/providers")
def providers(request: Request, check: bool = False):
    out = []
    for name, p in PROVIDERS.items():
        d = {"id": name, "label": p.label}
        if check:
            d.update(p.available())
        out.append(d)
    return {"providers": out, "default": "local",
            "notes": {"codex": "ChatGPTアカウントの利用枠を消費します。応答に1〜3分かかります。"}}
