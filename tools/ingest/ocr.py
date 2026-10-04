"""Windows内蔵OCR（Windows.Media.Ocr, 日本語）でページ画像から行テキストと座標を得る。

IPAの問題冊子PDFは画像のみでテキスト層を持たないため、OCRは
  1) 問題ごとの切り抜き位置（「問N」行の座標）を求める
  2) 検索・AI用の補助テキストを作る
ために使う。表示の正本は常に原本画像であり、OCRテキストは「機械読取」として扱う。
"""
from __future__ import annotations

import asyncio
from dataclasses import dataclass

import pymupdf
from winrt.windows.globalization import Language
from winrt.windows.graphics.imaging import BitmapAlphaMode, BitmapPixelFormat, SoftwareBitmap
from winrt.windows.media.ocr import OcrEngine
from winrt.windows.storage.streams import DataWriter

DPI = 200


@dataclass
class Line:
    text: str
    x0: float
    y0: float
    x1: float
    y1: float  # PDFポイント座標（72dpi）


_engine = None


def _get_engine() -> OcrEngine:
    global _engine
    if _engine is None:
        _engine = OcrEngine.try_create_from_language(Language("ja"))
        if _engine is None:
            raise RuntimeError("Windows OCR の日本語エンジンを作成できません")
    return _engine


async def _recognize(pix: pymupdf.Pixmap):
    writer = DataWriter()
    writer.write_bytes(pix.samples)  # RGBA
    bitmap = SoftwareBitmap.create_copy_with_alpha_from_buffer(
        writer.detach_buffer(), BitmapPixelFormat.RGBA8, pix.width, pix.height, BitmapAlphaMode.PREMULTIPLIED
    )
    return await _get_engine().recognize_async(bitmap)


def ocr_page(page: pymupdf.Page, dpi: int = DPI, clip: pymupdf.Rect | None = None) -> list[Line]:
    # 透明背景のまま渡すと文字以外が黒く潰れるため、不透明の白地に描いてからalphaを足す
    pix = pymupdf.Pixmap(page.get_pixmap(dpi=dpi, alpha=False, clip=clip), 1)
    ox, oy = (clip.x0, clip.y0) if clip else (0.0, 0.0)
    result = asyncio.run(_recognize(pix))
    scale = 72 / dpi
    lines = []
    for ln in result.lines:
        rects = [w.bounding_rect for w in ln.words]
        if not rects:
            continue
        # 日本語OCRは単語間に空白を入れるため除去する（英数字の語間だけは残す）
        words = [w.text for w in ln.words]
        text = words[0]
        for prev, cur in zip(words, words[1:]):
            sep = " " if prev[-1:].isascii() and cur[:1].isascii() and prev[-1:].isalnum() and cur[:1].isalnum() else ""
            text += sep + cur
        lines.append(Line(
            text=text,
            x0=ox + min(r.x for r in rects) * scale,
            y0=oy + min(r.y for r in rects) * scale,
            x1=ox + max(r.x + r.width for r in rects) * scale,
            y1=oy + max(r.y + r.height for r in rects) * scale,
        ))
    lines.sort(key=lambda l: (round(l.y0), l.x0))
    return lines
