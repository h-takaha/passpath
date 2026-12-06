"""切り抜き範囲の目視確認用シート。各問の切り抜き先頭（「問N」見出しの帯）を並べた画像を作る。

  python -m tools.ingest.sheet <exam> <outdir> [pool]   pool を渡すとそのプールだけ（同じ回に区分が多いとき）

左の数字（期待する問番号）と帯の中の「問N」が全行で一致すれば、問の分割は正しい。
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

import pymupdf

from app.content.render import display_clip

from .common import CACHE, POOLS

STRIP_H, STRIP_W, LABEL_W = 22, 250, 28


def make_sheet(exam: str, out: Path, pool: str | None = None) -> Path:
    pools = [p for p in sorted(POOLS.glob(f"{pool or '*'}/{exam}.json"))
             if json.loads(p.read_text("utf-8")).get("format") == "mcq4"]
    rows = []
    for p in pools:
        data = json.loads(p.read_text("utf-8"))
        src = pymupdf.open(CACHE / f"{data['question_doc']['id']}.pdf")
        for it in data["items"]:
            r = it["regions"][0]
            x0, y0, _, _ = r["rect"]
            rows.append((f"{data['part_label'][-1]}{it['no']}", src, r["page"], pymupdf.Rect(x0, y0, x0 + STRIP_W, y0 + STRIP_H),
                         "*" if not it["verified"] else ""))
    per_col = (len(rows) + 1) // 2
    sheet = pymupdf.open()
    page = sheet.new_page(width=2 * (LABEL_W + STRIP_W) + 10, height=per_col * STRIP_H + 10)
    for k, (label, src, pno, clip, mark) in enumerate(rows):
        col, row = divmod(k, per_col)
        ox, oy = 5 + col * (LABEL_W + STRIP_W), 5 + row * STRIP_H
        page.insert_text((ox, oy + 14), label + mark, fontsize=8, color=(0.8, 0, 0))
        strip = src[pno].get_pixmap(dpi=130, clip=display_clip(src[pno], clip))
        page.insert_image(pymupdf.Rect(ox + LABEL_W, oy, ox + LABEL_W + STRIP_W, oy + STRIP_H), pixmap=strip)
        page.draw_line((ox, oy + STRIP_H), (ox + LABEL_W + STRIP_W, oy + STRIP_H), color=(0.8, 0.8, 0.8), width=0.3)
    out.mkdir(parents=True, exist_ok=True)
    path = out / (f"sheet_{exam}_{pool}.png" if pool else f"sheet_{exam}.png")
    page.get_pixmap(dpi=130).save(path)
    return path


if __name__ == "__main__":
    print(make_sheet(sys.argv[1], Path(sys.argv[2]), sys.argv[3] if len(sys.argv) > 3 else None))
