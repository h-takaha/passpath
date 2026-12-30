"""別サイトのページから送らされた書き込み（CSRF）を断る FastAPI middleware。

ブラウザは覚えた Basic 認証を別サイト発のフォーム送信にも付けるので、認証だけでは防げない。
Sec-Fetch-Site と Origin はブラウザが付け、ページ側からは偽れない。
どちらも無い要求（curl やスクリプト）は、ブラウザ以外なので通す。
"""
from __future__ import annotations

from urllib.parse import urlsplit

_SAFE_METHODS = {"GET", "HEAD", "OPTIONS"}


def is_cross_site(request) -> bool:
    site = request.headers.get("sec-fetch-site")
    if site:
        return site not in ("same-origin", "none")
    # http://100.x のような平文 HTTP ではブラウザが Sec-Fetch-Site を送らないので、Origin で確かめる
    origin = request.headers.get("origin")
    if origin:
        host = request.headers.get("x-forwarded-host") or request.headers.get("host", "")
        return urlsplit(origin).netloc != host
    return False


async def reject_cross_site_writes(request, call_next):
    if request.method not in _SAFE_METHODS and is_cross_site(request):
        from fastapi.responses import JSONResponse

        return JSONResponse({"detail": "別サイトからの要求は受け付けません"}, status_code=403)
    return await call_next(request)
