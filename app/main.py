"""passpath — 複数の資格を1つのアプリで学ぶ学習コーチ。

  python -m app.main            （STUDY_HOST / STUDY_PORT、既定 0.0.0.0:8018）
"""
from __future__ import annotations

import os
from pathlib import Path

from fastapi import FastAPI, HTTPException
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles

from .ai import service as ai_service
from .api import ai_routes, common, reader_materials
from .auth import basic_auth_middleware
from .csrf_guard import reject_cross_site_writes
from .content.catalog import Catalog
from .content.reader_materials import ReaderMaterials
from .db import Database
from .extensions import st_experience
from .modules import essay, mcq, written

WEB = Path(__file__).resolve().parents[1] / "web"

EXTENSIONS = {st_experience.EXTENSION_ID: st_experience.router}


class RevalidatedStatic(StaticFiles):
    """画面の JS・CSS は毎回サーバーに新しいか確かめさせる（変わっていなければ 304 で中身は送らない）。

    Cache-Control が無いと、ブラウザは deploy 後も古い JS をしばらく使い続け、新しいボタンなどが出ない。
    """

    def file_response(self, *args, **kwargs):
        r = super().file_response(*args, **kwargs)
        r.headers["Cache-Control"] = "no-cache"
        return r


def create_app(db_path: Path | None = None, catalog: Catalog | None = None) -> FastAPI:
    app = FastAPI(title="passpath", docs_url=None, redoc_url=None)
    app.state.db = Database(db_path)
    app.state.catalog = catalog or Catalog()
    app.state.reader_materials = ReaderMaterials()
    ai_service.recover(app.state.db)
    app.middleware("http")(basic_auth_middleware)
    # 後から足した middleware が外側で先に動く。認証より前に、別サイト発の書き込みを断る。
    app.middleware("http")(reject_cross_site_writes)

    @app.get("/healthz", include_in_schema=False)
    def healthz():
        return {"ok": True, "courses": len(app.state.catalog.courses), "items": len(app.state.catalog.items)}

    for r in (common.router, mcq.router, written.router, essay.router, ai_routes.router, reader_materials.router):
        app.include_router(r)
    used = {e for c in app.state.catalog.courses.values() for e in c.extensions}
    for ext in used:
        app.include_router(EXTENSIONS[ext])

    app.mount("/static", RevalidatedStatic(directory=WEB), name="static")

    @app.get("/{path:path}", include_in_schema=False)
    def spa(path: str):
        # 画面はSPA。/api と /static 以外はすべて index.html を返し、クライアント側で表示を切り替える。
        # 存在しない /api や /static の URL に画面の HTML を返すと、誤りが 200 で隠れるので 404 にする
        if path.startswith(("api/", "static/")):
            raise HTTPException(404)
        return FileResponse(WEB / "index.html", headers={"Cache-Control": "no-cache"})

    return app


def load_dotenv(path: Path = Path(__file__).resolve().parents[1] / ".env") -> None:
    """repo 直下の .env を読む。既に設定済みの環境変数（Server Manager が配る値など）は上書きしない。"""
    if not path.exists():
        return
    for line in path.read_text("utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        k, v = line.split("=", 1)
        os.environ.setdefault(k.strip(), v.strip().strip('"').strip("'"))


def main() -> None:
    import uvicorn
    load_dotenv()
    uvicorn.run(create_app(), host=os.environ.get("STUDY_HOST", "0.0.0.0"), port=int(os.environ.get("STUDY_PORT", "8018")),
                log_level=os.environ.get("STUDY_LOG_LEVEL", "warning"))


if __name__ == "__main__":
    main()
