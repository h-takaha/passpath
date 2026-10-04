"""原本PDFからの切り抜き描画。教材の表示はすべてここを通す。

切り抜き範囲（regions）は、回転を適用した「見たままの」ページ座標（page.rect 基準）で保存している。
IPAの古いPDFには /Rotate 属性（90/270）を持つものがある。Page.get_pixmap(clip=...) はこの表示座標を
そのまま受け取るので変換は不要だが、Page.show_pdf_page(clip=...) は未回転座標を取るため使わないこと。
"""
from __future__ import annotations

import numpy as np
import pymupdf


def display_clip(page: pymupdf.Page, rect) -> pymupdf.Rect:
    """保存済みの表示座標を、page.rect の内側に収めた get_pixmap 用の clip にする。"""
    return pymupdf.Rect(rect) & page.rect


def trim_blank(pix: pymupdf.Pixmap, pad_pt: float = 6, dpi: int = 160) -> pymupdf.Pixmap:
    """完全に白い余白（左右と下端）だけを切り落とす。インクのある画素は1つも削らない（表示上の調整のみ）。"""
    a = np.frombuffer(pix.samples, dtype=np.uint8).reshape(pix.height, pix.width)
    ink = a < 235
    cols = np.where(ink.any(axis=0))[0]
    rows = np.where(ink.any(axis=1))[0]
    if not len(cols):
        return pix
    pad = int(pad_pt * dpi / 72)
    x0, x1 = max(0, cols[0] - pad), min(pix.width, cols[-1] + 1 + pad)
    y1 = min(pix.height, rows[-1] + 1 + pad)
    if x0 == 0 and x1 == pix.width and y1 == pix.height:
        return pix
    sub = np.ascontiguousarray(a[:y1, x0:x1])
    return pymupdf.Pixmap(pymupdf.csGRAY, int(x1 - x0), int(y1), sub.tobytes(), False)


def render_png(doc: pymupdf.Document, regions: list[dict], dpi: int = 160, trim: bool = False) -> bytes:
    """regions を縦に連結した1枚のPNGを返す（ページを跨ぐ問は継ぎ目に細い区切り線を入れる）。"""
    pixes = [doc[r["page"]].get_pixmap(dpi=dpi, clip=display_clip(doc[r["page"]], r["rect"]), colorspace=pymupdf.csGRAY)
             for r in regions]
    if trim:
        pixes = [trim_blank(p, dpi=dpi) for p in pixes]
    if len(pixes) == 1:
        return pixes[0].tobytes("png")
    gap = 6
    width = max(p.width for p in pixes)
    height = sum(p.height for p in pixes) + gap * (len(pixes) - 1)
    out = pymupdf.Pixmap(pymupdf.csGRAY, pymupdf.IRect(0, 0, width, height), False)
    out.clear_with(255)
    y = 0
    for i, p in enumerate(pixes):
        p.set_origin(0, y)
        out.copy(p, p.irect)
        y += p.height
        if i < len(pixes) - 1:
            out.set_rect(pymupdf.IRect(0, y + gap // 2 - 1, width, y + gap // 2), (200,))
            y += gap
    return out.tobytes("png")
