"""認証済みの学習画面でだけ読者特典PDFを配信する。B-1は最新答案の提出後。"""
from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import FileResponse, Response
import pymupdf

from .common import ctx, get_course

router = APIRouter()
HEADERS = {"Cache-Control": "private, no-store", "X-Content-Type-Options": "nosniff"}


def _material(cid: str, item_id: str, request: Request):
    db, cat = ctx(request)
    course = get_course(cat, cid)
    item = cat.items.get(item_id)
    if not item or item["format"] not in ("written", "essay") or not item["verified"] or not course.subject_for_pool(item["pool"]):
        raise HTTPException(404, "資料がありません")
    if item["format"] == "written":
        row = db.one("SELECT submitted_at FROM written_answers WHERE course=? AND item_id=? ORDER BY id DESC LIMIT 1",
                     (cid, item_id))
        if not row or not row["submitted_at"]:
            raise HTTPException(403, "提出すると翔泳社の解答・解説を開けます")
    store = request.app.state.reader_materials
    path = store.path(item_id)
    if path is None:
        raise HTTPException(404, "確認済みの読者特典PDFがありません")
    return path, store.documents[item_id]


@router.get("/api/courses/{cid}/reader-materials/{item_id}/pdf")
def pdf(cid: str, item_id: str, request: Request):
    path, entry = _material(cid, item_id, request)
    return FileResponse(path, media_type="application/pdf", filename=entry["original_name"],
                        content_disposition_type="inline", headers=HEADERS)


@router.get("/api/courses/{cid}/reader-materials/{item_id}/pages/{page}")
def page_image(cid: str, item_id: str, page: int, request: Request):
    path, entry = _material(cid, item_id, request)
    if not 1 <= page <= entry["pages"]:
        raise HTTPException(404, "ページがありません")
    try:
        with pymupdf.open(path) as doc:
            image = doc[page - 1].get_pixmap(dpi=130, alpha=False).tobytes("png")
    except (RuntimeError, ValueError, IndexError, OSError):
        raise HTTPException(404, "PDFを表示できません")
    return Response(image, media_type="image/png", headers=HEADERS)
