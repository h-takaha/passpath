"""AI家庭教師のAPI。四択の解説・追加質問、記述・論述の会話を同じ仕組みで扱う。"""
from __future__ import annotations

import json
import re

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import FileResponse
from pydantic import BaseModel

from ..ai import service as ai
from ..ai.prompts import (CODEX_ONLY_QUICKS, GENERIC_QUICKS, PERSONAL_QUICKS, QUICK_PROMPTS, WRITTEN_INFOGRAPHIC_PROMPTS, X_INFOGRAPHIC_PROMPTS,
                          mcq_explain_prompt, mcq_personal_prompt)
from ..ai.providers import CODEX_EFFORT_LABELS, PROVIDERS, codex_choice, codex_models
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
    force: bool = False        # 保存済みの解説があっても作り直す
    cache_only: bool = False   # 保存済みがあれば出す。無ければ何もしない
    codex_model: str | None = None   # Codex のモデル（一覧に無いものは既定に戻す）
    codex_effort: str | None = None  # Codex の推論の深さ


QUICK_DISPLAY = {"explain": "この問題を解説してください", "infographic": "図解（インフォグラフィック）を作ってください",
                 "infographic_elementary": "図解（小学生向け）を作ってください"}


@router.post("/api/ai/ask")
def ask(a: AskIn, request: Request):
    db, cat = ctx(request)
    course = get_course(cat, a.course)
    item = cat.items.get(a.item_id) if a.item_id else None
    if a.item_id and not item:
        raise HTTPException(404)
    if a.quick in CODEX_ONLY_QUICKS:
        a.provider = "codex"  # 図解は画面の選択に関わらず Codex で作る（保存済みがあれば呼ばない）
    if a.provider not in PROVIDERS:
        raise HTTPException(400, "unknown provider")
    thread = a.thread or f"{a.course}:{a.item_id}:{a.kind}"
    cache_key, personal, choice = None, True, None
    if a.quick and a.kind == "mcq" and item and item["format"] in ("mcq4", "mcqx"):
        if a.quick in GENERIC_QUICKS:
            # 学習者に依らない解説: 問題ごとに保存して使い回す
            # 図解は画像で作るので、以前の図（JSONだけ）とは別のキーで保存する
            cache_key, personal = ai.IMAGE_KEYS.get(a.quick, a.quick), False
            text = (mcq_explain_prompt(item) if a.quick == "explain"
                    else X_INFOGRAPHIC_PROMPTS[a.quick] if item["format"] == "mcqx" and a.quick in X_INFOGRAPHIC_PROMPTS
                    else QUICK_PROMPTS[a.quick])
        elif a.quick in PERSONAL_QUICKS:
            # 選んだ選択肢に依る解説: 問題×選択肢ごとに保存する
            last = db.one("SELECT choice FROM attempts WHERE course=? AND item_id=? AND correct=0 AND choice IS NOT NULL "
                          "ORDER BY id DESC LIMIT 1", (course.id, item["id"]))
            if not last:
                raise HTTPException(400, "この問題で間違えた回答がありません")
            choice = last["choice"]
            cache_key, personal = f"{a.quick}:{choice}", False
            text = mcq_personal_prompt(a.quick, item, choice)
        else:
            raise HTTPException(400)
        display = QUICK_DISPLAY.get(a.quick) or QUICK_PROMPTS[a.quick].split("\n")[0]
    elif a.quick in CODEX_ONLY_QUICKS and a.kind == "written" and item and item["format"] == "written":
        # 記述式の図解: 学習者の答案に依らないので、問題ごとに保存して使い回す（四択と同じキー）
        cache_key, personal = ai.IMAGE_KEYS[a.quick], False
        text, display = WRITTEN_INFOGRAPHIC_PROMPTS[a.quick], QUICK_DISPLAY[a.quick]
    elif a.quick in CODEX_ONLY_QUICKS:
        raise HTTPException(400, "この問題は図解の対象外です")
    elif a.quick:
        if a.quick not in QUICK_PROMPTS or a.quick == "explain":
            raise HTTPException(400)
        text, display = QUICK_PROMPTS[a.quick], QUICK_DISPLAY.get(a.quick) or QUICK_PROMPTS[a.quick].split("\n")[0]
    elif a.text and a.text.strip():
        text = display = a.text.strip()[:4000]
    else:
        raise HTTPException(400, "質問を入力してください")
    r = ai.ask(db, cat, thread=thread, course_id=a.course, item_id=a.item_id, kind=a.kind, text=text,
               provider=a.provider, display=display, essay_id=a.essay_id, cache_key=cache_key, force=a.force,
               cache_only=a.cache_only, personal=personal, choice=choice,
               codex={"model": a.codex_model, "effort": a.codex_effort})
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
                        "created_at": m["created_at"], "finished_at": m["finished_at"], "provenance": "ai",
                        "cached": bool(m["cached"]), "quick": (m["cache_key"] or "").split(":")[0] or None})
    return {"thread": thread, "messages": out}


@router.delete("/api/ai/messages/{mid}")
def delete_message(mid: int, request: Request):
    """不要なAIの応答を消す（保存済みの解説なら保存も消す）。教材には触れない。"""
    db, _ = ctx(request)
    try:
        return ai.delete_message(db, mid)
    except LookupError:
        raise HTTPException(404)
    except ValueError as e:
        raise HTTPException(409, str(e))


@router.get("/api/ai/images/{name}")
def ai_image(name: str, request: Request):
    """AIの図解（画像）。名前は内容の sha256 なので、同じ名前の中身は変わらない。"""
    if not re.fullmatch(r"[0-9a-f]{24}\.png", name):
        raise HTTPException(404)
    path = ai.AI_IMAGES / name
    if not path.exists():
        raise HTTPException(404)
    return FileResponse(path, media_type="image/png", headers={"Cache-Control": "private, max-age=31536000, immutable"})


@router.get("/api/ai/codex/models")
def codex_model_list():
    """画面で選べる Codex のモデルと推論の深さ（Codex CLI が持つ一覧から）。"""
    model, effort = codex_choice()
    return {"models": codex_models(), "default": {"model": model, "effort": effort}, "effort_labels": CODEX_EFFORT_LABELS}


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
