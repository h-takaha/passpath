"""AIへの質問をジョブとして実行する（応答に数十秒かかるため、画面はポーリングで待つ）。

会話はスレッド単位で保存し、全ての応答に provider / model / 生成時刻を残す。応答は常に「AI生成」として扱う。
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import threading
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from ..content.catalog import Catalog
from ..db import Database, now_iso
from . import infographic, shared
from .saved_images import image_exists
from .prompts import PROMPT_VERSION, SYSTEM, build_context
from .providers import ProviderError, Result, codex_choice, get_provider

_executor = ThreadPoolExecutor(max_workers=2, thread_name_prefix="ai")
# 図解（画像）は1件 2〜10 分かかるので別の列で回し、解説の生成を待たせない
_image_executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix="ai-image")
IMAGE_KEY = "infographic:image"   # 図解（画像）の保存キー
MEMO_KEY = "infographic:memo"     # 図解の①「教えるメモ」（検証済み JSON）の保存キー
ELEMENTARY_IMAGE_KEY = "infographic_elementary:image"
ELEMENTARY_MEMO_KEY = "infographic_elementary:memo"
IMAGE_KEYS = {"infographic": IMAGE_KEY, "infographic_elementary": ELEMENTARY_IMAGE_KEY}
MEMO_KEYS = {IMAGE_KEY: MEMO_KEY, ELEMENTARY_IMAGE_KEY: ELEMENTARY_MEMO_KEY}
AI_IMAGES = Path(os.environ.get("STUDY_AI_IMAGES", Path(__file__).resolve().parents[2] / "var" / "ai_images"))
_lock = threading.Lock()


def recover(db: Database) -> None:
    with db.tx() as c:
        c.execute("UPDATE ai_messages SET status='error', error='サーバー再起動で中断されました。もう一度質問してください。', "
                  "finished_at=? WHERE status='pending'", (now_iso(),))


def thread_messages(db: Database, thread: str) -> list[dict]:
    return [dict(r) for r in db.q("SELECT * FROM ai_messages WHERE thread=? ORDER BY id", (thread,))]


def cache_lookup(db: Database, item_id: str, key: str) -> dict | None:
    if key in MEMO_KEYS:
        # 利用者が作った図解は版が変わっても残す。画像がないメモだけの結果は対象外。
        for r in db.q("SELECT * FROM ai_cache WHERE item_id=? AND key=? "
                      "ORDER BY (version=?) DESC, created_at DESC, id DESC", (item_id, key, PROMPT_VERSION)):
            if image_exists(r["content"], AI_IMAGES):
                return dict(r)
        return None
    r = db.one("SELECT * FROM ai_cache WHERE item_id=? AND key=? AND version=?", (item_id, key, PROMPT_VERSION))
    return dict(r) if r else None


def delete_message(db: Database, mid: int) -> dict:
    """利用者が不要と判断したAIの応答を消す。直前の質問も一緒に消す。

    保存済みの解説（cache_key あり）は ai_cache からも消し、次に開いたときに出てこないようにする
    （もう一度頼めば作り直す）。図解は元にした「教えるメモ」と、どこからも参照されなくなった画像も消す。
    作成中の応答は、終わった時点で保存し直されてしまうので消さない。
    """
    m = db.one("SELECT * FROM ai_messages WHERE id=?", (mid,))
    if not m or m["role"] != "assistant":
        raise LookupError(mid)
    if m["status"] == "pending":
        raise ValueError("作成中の応答は削除できません。終わってから削除してください。")
    keys = []
    if m["cache_key"] and m["item_id"]:
        memo_key = MEMO_KEYS.get(m["cache_key"])
        keys = [m["cache_key"]] + ([memo_key] if memo_key else [])
    images = set(re.findall(r"[0-9a-f]{24}\.png", m["content"] or ""))
    with db.tx() as c:
        # 直前の行が質問なら一緒に消す（質問と応答は続けて入れている）
        prev = db.one("SELECT id, role FROM ai_messages WHERE thread=? AND id<? ORDER BY id DESC LIMIT 1",
                      (m["thread"], mid))
        ids = [mid] + ([prev["id"]] if prev and prev["role"] == "user" else [])
        c.executemany("DELETE FROM ai_messages WHERE id=?", [(i,) for i in ids])
        cached = 0
        for k in keys:
            for r in c.execute("SELECT content FROM ai_cache WHERE item_id=? AND key=?", (m["item_id"], k)).fetchall():
                images.update(re.findall(r"[0-9a-f]{24}\.png", r[0] or ""))
            cached += c.execute("DELETE FROM ai_cache WHERE item_id=? AND key=?", (m["item_id"], k)).rowcount
    if m["provider"] == shared.PROVIDER and m["cache_key"] and m["item_id"]:
        # 削除した公開図解は、次に開いたときに公開元から取り込み直さない
        with db.tx() as c:
            c.execute("INSERT INTO ai_cache(item_id, key, version, content, provider, model, created_at) VALUES (?,?,?,?,?,?,?) "
                      "ON CONFLICT(item_id, key, version) DO NOTHING",
                      (m["item_id"], shared.dismiss_key(m["cache_key"]), "-", "{}", shared.PROVIDER, "", now_iso()))
    return {"deleted_messages": ids, "deleted_cache": cached, "deleted_images": _remove_unused_images(db, images)}


def _remove_unused_images(db: Database, images: set[str]) -> list[str]:
    removed = []
    for name in sorted(images):
        like = f"%{name}%"
        if db.one("SELECT 1 FROM ai_cache WHERE content LIKE ? UNION SELECT 1 FROM ai_messages WHERE content LIKE ?",
                  (like, like)):
            continue  # 別の会話にまだ出ている画像は残す
        path = AI_IMAGES / name
        if path.exists():
            path.unlink()
            removed.append(name)
    return removed


def _drop_withdrawn_shared(db: Database, item: dict | None, cache_key: str) -> None:
    """取り込んだ公開図解が公開元で取り下げ・差し替えられていたら、手元の保存と会話から消す。
    公開元に届かないときは何もしない（取り込み済みの図解を使い続ける）。"""
    if not item:
        return
    rows = db.q("SELECT id, content FROM ai_cache WHERE item_id=? AND key=? AND provider=?",
                (item["id"], cache_key, shared.PROVIDER))
    if not rows:
        return
    current = shared.current_image(item, cache_key)
    if current is shared.UNKNOWN:
        return
    stale = {shared.image_name(r["content"]) for r in rows} - {current}
    if not stale:
        return
    msgs = db.q("SELECT id, thread, content FROM ai_messages WHERE item_id=? AND cache_key=? AND provider=? AND role='assistant'",
                (item["id"], cache_key, shared.PROVIDER))
    with db.tx() as c:
        c.executemany("DELETE FROM ai_cache WHERE id=?",
                      [(r["id"],) for r in rows if shared.image_name(r["content"]) in stale])
        for m in msgs:
            if shared.image_name(m["content"]) not in stale:
                continue
            prev = c.execute("SELECT id, role FROM ai_messages WHERE thread=? AND id<? ORDER BY id DESC LIMIT 1",
                             (m["thread"], m["id"])).fetchone()
            c.execute("DELETE FROM ai_messages WHERE id=?", (m["id"],))
            if prev and prev[1] == "user":
                c.execute("DELETE FROM ai_messages WHERE id=?", (prev[0],))
    _remove_unused_images(db, {n for n in stale if n})


def ask(db: Database, cat: Catalog, *, thread: str, course_id: str, item_id: str | None, kind: str, text: str,
        provider: str = "local", display: str | None = None, essay_id: int | None = None, meta: dict | None = None,
        cache_key: str | None = None, force: bool = False, cache_only: bool = False,
        personal: bool = True, choice: str | None = None, codex: dict | None = None) -> dict:
    """AIへの依頼。cache_key があれば、保存済みの解説を AI を呼ばずに返す（force=True で作り直す）。

    codex は Codex を使うときのモデルと推論の深さ（{"model", "effort"}）。使えない値は既定に戻す。

    cache_only=True は「保存済みがあれば出し、無ければ何もしない」（正解したときに解説を自動表示する用）。
    """
    if cache_key in MEMO_KEYS and item_id:
        _drop_withdrawn_shared(db, cat.items.get(item_id), cache_key)
    if cache_key and item_id and not force:
        # 同じスレッドに同じ依頼が既にあれば、それを返す（開き直すたびに重複させない）。
        # ただし画像を作れなかった図解（done だが image が null。保存もしていない）は返さず、新しく依頼する
        # （保存済みのメモを使い、画像だけ作り直す）。
        same = db.one("SELECT id, cached FROM ai_messages WHERE thread=? AND role='assistant' AND cache_key=? "
                      "AND status IN ('done','pending') "
                      "AND NOT (status='done' AND json_valid(content) AND json_type(content, '$.image')='null') "
                      "ORDER BY id DESC LIMIT 1", (thread, cache_key))
        if same:
            return {"message_id": same["id"], "cached": bool(same["cached"]), "reused": True}
        hit = cache_lookup(db, item_id, cache_key)
        if not hit and cache_key in MEMO_KEYS:
            # 自分で作る（ChatGPT の利用枠を使う）前に、公開図解を探す（AI生成・未確認として表示する）
            hit = shared.lookup(db, cat.items.get(item_id), cache_key, AI_IMAGES)
        if hit:
            ts = now_iso()
            with db.tx() as c:
                c.execute("INSERT INTO ai_messages(thread, course, item_id, role, kind, content, status, created_at, finished_at) "
                          "VALUES (?,?,?,?,?,?,?,?,?)",
                          (thread, course_id, item_id, "user", kind,
                           json.dumps({"text": text, "display": display or text}, ensure_ascii=False), "done", ts, ts))
                cur = c.execute(
                    "INSERT INTO ai_messages(thread, course, item_id, role, kind, content, provider, model, status, "
                    "created_at, finished_at, cache_key, cached) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,1)",
                    (thread, course_id, item_id, "assistant", kind, hit["content"], hit["provider"], hit["model"], "done",
                     hit["created_at"], hit["created_at"], cache_key))
                c.execute("UPDATE ai_cache SET hits=hits+1 WHERE id=?", (hit["id"],))
            return {"message_id": cur.lastrowid, "cached": True}
    if cache_only:
        return {"message_id": None, "cached": False}
    ts = now_iso()
    with db.tx() as c:
        c.execute("INSERT INTO ai_messages(thread, course, item_id, role, kind, content, status, created_at, finished_at) "
                  "VALUES (?,?,?,?,?,?,?,?,?)",
                  (thread, course_id, item_id, "user", kind, json.dumps({"text": text, "display": display or text},
                                                                        ensure_ascii=False), "done", ts, ts))
        cur = c.execute("INSERT INTO ai_messages(thread, course, item_id, role, kind, provider, status, created_at, cache_key) "
                        "VALUES (?,?,?,?,?,?,?,?,?)",
                        (thread, course_id, item_id, "assistant", kind, provider, "pending", ts, cache_key))
        mid = cur.lastrowid
    (_image_executor if cache_key in MEMO_KEYS else _executor).submit(
        _run, db, cat, mid, thread, course_id, item_id, kind, provider, essay_id, meta or {},
                     cache_key, personal, choice, codex, force)
    return {"message_id": mid, "cached": False}


def _run(db: Database, cat: Catalog, mid: int, thread: str, course_id: str, item_id: str | None, kind: str,
         provider_name: str, essay_id: int | None, meta: dict, cache_key: str | None = None,
         personal: bool = True, choice: str | None = None, codex: dict | None = None, force: bool = False) -> None:
    try:
        course = cat.courses[course_id]
        item = cat.items.get(item_id) if item_id else None
        essay = None
        if essay_id:
            r = db.one("SELECT * FROM essays WHERE id=?", (essay_id,))
            if r:
                essay = {k: (json.loads(r[k]) if k in ("analysis", "experience_ids", "outline", "body") else r[k])
                         for k in r.keys()}
        context, images = build_context(kind, cat, course, item, db, essay, personal=personal, choice=choice)
        if cache_key:
            # 保存する依頼は会話履歴に依らず単独で作る（保存した内容が、前の会話の流れに左右されないように）
            me = db.one("SELECT content FROM ai_messages WHERE thread=? AND role='user' AND id<? ORDER BY id DESC LIMIT 1",
                        (thread, mid))
            msgs = [{"role": "user", "content": json.loads(me["content"])["text"]}]
        else:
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
        save_cache = True
        if cache_key in MEMO_KEYS:
            content, result, save_cache = _infographic_image(
                db, item, provider, msgs, images, codex, force, elementary=cache_key == ELEMENTARY_IMAGE_KEY)
        else:
            result = provider.generate(SYSTEM, msgs, images, codex=codex)
            content = result.text
        if kind == "experience" and meta.get("valid_ids") is not None:
            content = _validate_suggestions(content, set(meta["valid_ids"]))
        ts = now_iso()
        with db.tx() as c:
            c.execute("UPDATE ai_messages SET content=?, provider=?, model=?, status='done', finished_at=? WHERE id=?",
                      (content, result.provider, result.model, ts, mid))
            if cache_key and item_id and save_cache:
                c.execute("INSERT INTO ai_cache(item_id, key, version, content, provider, model, created_at) "
                          "VALUES (?,?,?,?,?,?,?) ON CONFLICT(item_id, key, version) DO UPDATE SET "
                          "content=excluded.content, provider=excluded.provider, model=excluded.model, "
                          "created_at=excluded.created_at",
                          (item_id, cache_key, PROMPT_VERSION, content, result.provider, result.model, ts))
    except (ProviderError, Exception) as e:  # noqa: BLE001 — 失敗は画面に表示して再試行できるようにする
        with db.tx() as c:
            c.execute("UPDATE ai_messages SET status='error', error=?, finished_at=? WHERE id=?",
                      (str(e)[:800], now_iso(), mid))


def _infographic_image(db: Database, item: dict, provider, msgs: list[dict], images: list[bytes],
                       codex: dict | None = None, force: bool = False, *, elementary: bool = False):
    """図解（画像）: ① 何を理解させたいかの「教えるメモ」を作って検証する（保存して再利用）→ ② 目的とメモから画像を1枚作る。

    返り値は (content, result, save_cache)。画像が作れなかったときは、メモを文章で出せるよう content に入れて返すが、
    保存はしない（次に開いたときに画像生成をやり直す）。force（作り直す）のときはメモから作り直す。
    """
    memo_key = ELEMENTARY_MEMO_KEY if elementary else MEMO_KEY
    hit = None if force else cache_lookup(db, item["id"], memo_key)
    if hit:
        memo = json.loads(hit["content"])
    else:
        result = provider.generate(SYSTEM, msgs, images, codex=codex)
        # 形が足りない・正答が公式と食い違うメモは ValueError（エラーとして表示し、保存しない）
        memo = infographic.normalize_for(item, result.text)
        with db.tx() as c:
            c.execute("INSERT INTO ai_cache(item_id, key, version, content, provider, model, created_at) VALUES (?,?,?,?,?,?,?) "
                      "ON CONFLICT(item_id, key, version) DO UPDATE SET content=excluded.content, provider=excluded.provider, "
                      "model=excluded.model, created_at=excluded.created_at",
                      (item["id"], memo_key, PROMPT_VERSION, json.dumps(memo, ensure_ascii=False), result.provider,
                       result.model, now_iso()))
    image_model = "{} {}（画像）".format(*codex_choice(**(codex or {})))
    try:
        png = get_provider("codex").generate_image(infographic.to_image_prompt(memo, elementary=elementary), codex=codex)
    except ProviderError as e:
        return (json.dumps({"memo": memo, "image": None, "image_error": str(e)[:300]}, ensure_ascii=False),
                Result("", "codex", image_model), False)
    name = hashlib.sha256(png).hexdigest()[:24] + ".png"
    AI_IMAGES.mkdir(parents=True, exist_ok=True)
    (AI_IMAGES / name).write_bytes(png)
    return json.dumps({"memo": memo, "image": name}, ensure_ascii=False), Result("", "codex", image_model), True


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
