"""fail-closed な Basic 認証（他の自作ツールと同じ規約）。

- BASIC_AUTH_PASSWORD 未設定なら /healthz 以外は 401（設定漏れが無認証公開にならないように）
- BASIC_AUTH_USER の既定は admin。Server Manager が稼働 clone の .env から配る
- 認証後はパスワードから導出したセッション Cookie で通す（Cookie に平文パスワードを入れない）
"""
from __future__ import annotations

import base64
import binascii
import hashlib
import hmac
import os
import secrets

from fastapi import Request
from fastapi.responses import Response

COOKIE = "study_session"
OPEN_PATHS = {"/healthz"}


def _token(password: str) -> str:
    return hmac.new(password.encode(), b"study-session-v1", hashlib.sha256).hexdigest()


async def basic_auth_middleware(request: Request, call_next):
    if request.url.path in OPEN_PATHS:
        return await call_next(request)
    unauthorized = Response(status_code=401, headers={"WWW-Authenticate": 'Basic realm="Study"'}, content="Unauthorized")
    password = os.getenv("BASIC_AUTH_PASSWORD")
    if not password:
        return unauthorized
    token = _token(password)
    if secrets.compare_digest(request.cookies.get(COOKIE, ""), token):
        return await call_next(request)
    auth = request.headers.get("Authorization", "")
    if auth.startswith("Basic "):
        try:
            user, pw = base64.b64decode(auth[6:], validate=True).decode("utf-8").split(":", 1)
        except (binascii.Error, UnicodeDecodeError, ValueError):
            return unauthorized
        if secrets.compare_digest(user, os.getenv("BASIC_AUTH_USER") or "admin") and secrets.compare_digest(pw, password):
            response = await call_next(request)
            response.set_cookie(COOKIE, token, httponly=True, samesite="lax", max_age=86400 * 30)
            return response
    return unauthorized
