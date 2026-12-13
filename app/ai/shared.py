"""公開図解: 誰かが作って公開した図解を、自分で作る（ChatGPT の利用枠を使う）前に探して使う。

公開図解は AI が作ったもので、人は確認していない（「AI生成・未確認」と表示する）。
受け取った教えるメモは、作ったときと同じ検証（公式の正答との突き合わせ）を通ったものだけ使い、
画像は目録の sha256 と一致したものだけ保存する。

目録（index.json）の形:
  {"format": 1, "generated_at": "...", "notice": "...",
   "items": {"<item_id>": {"infographic": {"image": "images/<24桁>.png", "sha256": "<64桁>", "bytes": 123,
                                           "memo": {...}, "model": "...", "created_at": "...", "citation": "..."},
                           "infographic_elementary": {...}}}}

公開先は環境変数 PASSPATH_SHARED_INFOGRAPHICS_URL（目録と images/ を置いた URL）。空なら使わない。
公開先に届かないときは、これまでどおり自分で作る（公開図解が無くても動く）。
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import threading
import time
import urllib.request
from pathlib import Path

from ..db import Database, now_iso
from . import infographic
from .prompts import PROMPT_VERSION

FORMAT = 1
KINDS = {"infographic:image": "infographic", "infographic_elementary:image": "infographic_elementary"}
PROVIDER = "shared"
INDEX_TTL = 6 * 3600       # 目録を取り直す間隔（秒）
FAIL_BACKOFF = 10 * 60     # 届かなかったとき、次に試すまでの間隔（秒）
TIMEOUT = 4                # 画面の操作を待たせないよう短く
MAX_INDEX = 50 * 1024 * 1024
MAX_IMAGE = 20 * 1024 * 1024
IMAGE_RE = re.compile(r"images/([0-9a-f]{24}\.png)")
NOTICE = "この図解は AI が生成したもので、人による確認をしていません。誤りを含む場合があります。正答は公式の解答で確認してください。"

_lock = threading.Lock()
_state: dict = {"url": None, "index": None, "fetched": 0.0, "failed": 0.0}


def base_url() -> str:
    return os.environ.get("PASSPATH_SHARED_INFOGRAPHICS_URL", "").strip().rstrip("/")


def _get(url: str, limit: int) -> bytes:
    req = urllib.request.Request(url, headers={"User-Agent": "passpath"})
    with urllib.request.urlopen(req, timeout=TIMEOUT) as r:  # noqa: S310 — 利用者が設定した公開先だけを読む
        data = r.read(limit + 1)
    if len(data) > limit:
        raise ValueError(f"大きすぎます: {url}")
    return data


def _index(url: str) -> dict | None:
    """目録を取る（しばらくは手元に持っておく。届かないときはしばらく試さない）。"""
    now = time.time()
    with _lock:
        if _state["url"] != url:
            _state.update(url=url, index=None, fetched=0.0, failed=0.0)
        if _state["index"] is not None and now - _state["fetched"] < INDEX_TTL:
            return _state["index"]
        if now - _state["failed"] < FAIL_BACKOFF:
            return _state["index"]  # 古い目録があればそれを使う
    try:
        data = json.loads(_get(f"{url}/index.json", MAX_INDEX))
        if not isinstance(data, dict) or data.get("format") != FORMAT or not isinstance(data.get("items"), dict):
            raise ValueError("目録の形式が違います")
    except Exception:  # noqa: BLE001 — 公開先の不調で学習を止めない
        with _lock:
            _state["failed"] = now
            return _state["index"]
    with _lock:
        _state.update(index=data, fetched=now, failed=0.0)
    return data


def reset() -> None:
    """手元に持っている目録を捨てる（テスト・設定の変更用）。"""
    with _lock:
        _state.update(url=None, index=None, fetched=0.0, failed=0.0)


UNKNOWN = object()  # 目録を確かめられない（未設定・公開元に届かない）


def image_name(content: str | None) -> str | None:
    try:
        name = json.loads(content or "").get("image")
    except (ValueError, AttributeError):
        return None
    return name if isinstance(name, str) else None


def current_image(item: dict | None, cache_key: str):
    """公開元の目録で、今公開されている画像の名前。取り下げられていれば None、確かめられなければ UNKNOWN。"""
    kind = KINDS.get(cache_key)
    url = base_url()
    if not kind or not url or not item:
        return UNKNOWN
    index = _index(url)
    if index is None:
        return UNKNOWN  # 公開元に届かないときは、取り込み済みの図解を使い続ける
    entry = (index["items"].get(item["id"]) or {}).get(kind)
    m = IMAGE_RE.fullmatch(str(entry.get("image", ""))) if isinstance(entry, dict) else None
    return m.group(1) if m else None


def dismiss_key(cache_key: str) -> str:
    return f"{cache_key}:shared_dismissed"


def lookup(db: Database, item: dict, cache_key: str, image_dir: Path) -> dict | None:
    """公開図解があれば画像を取って保存し、ai_cache の行として返す。無い・使えないときは None。"""
    kind = KINDS.get(cache_key)
    url = base_url()
    if not kind or not url or not item:
        return None
    if db.one("SELECT 1 FROM ai_cache WHERE item_id=? AND key=?", (item["id"], dismiss_key(cache_key))):
        return None  # 利用者が削除した公開図解は、取り込み直さない（自分で作るのは「図解」ボタンから）
    index = _index(url)
    entry = ((index or {}).get("items", {}).get(item["id"]) or {}).get(kind)
    if not isinstance(entry, dict):
        return None
    try:
        m = IMAGE_RE.fullmatch(str(entry.get("image", "")))
        digest = str(entry.get("sha256", ""))
        if not m or not re.fullmatch(r"[0-9a-f]{64}", digest) or m.group(1) != digest[:24] + ".png":
            return None
        # 作ったときと同じ検証を通す（公式の正答と食い違うメモは使わない）
        memo = infographic.normalize_for(item, json.dumps(entry.get("memo"), ensure_ascii=False))
        name = m.group(1)
        path = image_dir / name
        if not (path.exists() and hashlib.sha256(path.read_bytes()).hexdigest() == digest):
            png = _get(f"{url}/{m.group(0)}", MAX_IMAGE)
            if hashlib.sha256(png).hexdigest() != digest or not png.startswith(b"\x89PNG\r\n\x1a\n"):
                return None
            image_dir.mkdir(parents=True, exist_ok=True)
            tmp = path.with_suffix(".part")
            tmp.write_bytes(png)
            tmp.replace(path)
    except Exception:  # noqa: BLE001 — 使えない公開図解は無視して、これまでどおり自分で作る
        return None
    model = str(entry.get("model") or "")[:80]
    created = str(entry.get("created_at") or "")[:40] or now_iso()
    content = json.dumps({"memo": memo, "image": name,
                          "shared": {"unverified": True, "source": url, "model": model, "created_at": created,
                                     "notice": NOTICE}}, ensure_ascii=False)
    with db.tx() as c:
        c.execute("INSERT INTO ai_cache(item_id, key, version, content, provider, model, created_at) VALUES (?,?,?,?,?,?,?) "
                  "ON CONFLICT(item_id, key, version) DO UPDATE SET content=excluded.content, provider=excluded.provider, "
                  "model=excluded.model, created_at=excluded.created_at",
                  (item["id"], cache_key, PROMPT_VERSION, content, PROVIDER, model, created))
    row = db.one("SELECT * FROM ai_cache WHERE item_id=? AND key=? AND version=?", (item["id"], cache_key, PROMPT_VERSION))
    return dict(row) if row else None
