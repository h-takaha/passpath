"""午後Ⅰ・午後Ⅱの問ページ割当ての目視確認用シート。

  python -m tools.ingest.pm_sheet <outdir> [pool]

各問の「先頭ページの上端」と「最終ページの上端」を並べる。先頭帯に「問N」の見出し（または題名）が、
最終帯にその問の本文（設問など）が写っていれば割当ては正しい。
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

import pymupdf

from .common import CACHE, PM_PARTS, POOLS

STRIP_H, STRIP_W, LABEL_W = 40, 300, 80


def make_sheet(pool: str, out: Path) -> Path:
    rows = []
    for p in sorted(POOLS.glob(f"{pool}/*.json"), reverse=True):
        d = json.loads(p.read_text("utf-8"))
        src = pymupdf.open(CACHE / f"{d['question_doc']['id']}.pdf")
        for it in d["items"]:
            for tag, pno in (("先頭", it["pages"][0]), ("最終", it["pages"][-1])):
                page = src[pno]
                r = page.rect
                rows.append((f"{d['exam']} 問{it['no']} {tag} p{pno}", page,
                             pymupdf.Rect(r.x0 + 30, r.y0 + 45, r.x0 + 30 + STRIP_W * 1.4, r.y0 + 45 + STRIP_H * 1.4)))
    per_col = (len(rows) + 1) // 2
    sheet = pymupdf.open()
    sp = sheet.new_page(width=2 * (LABEL_W + STRIP_W) + 10, height=per_col * STRIP_H + 10)
    for k, (label, page, clip) in enumerate(rows):
        col, row = divmod(k, per_col)
        ox, oy = 5 + col * (LABEL_W + STRIP_W), 5 + row * STRIP_H
        sp.insert_text((ox, oy + 12), label, fontsize=6.5, fontname="japan", color=(0.8, 0, 0))
        sp.insert_image(pymupdf.Rect(ox + LABEL_W, oy, ox + LABEL_W + STRIP_W, oy + STRIP_H),
                        pixmap=page.get_pixmap(dpi=90, clip=clip))
        sp.draw_line((ox, oy + STRIP_H), (ox + LABEL_W + STRIP_W, oy + STRIP_H), color=(0.7, 0.7, 0.7), width=0.3)
    out.mkdir(parents=True, exist_ok=True)
    path = out / f"pmsheet_{pool}.png"
    sp.get_pixmap(dpi=120).save(path)
    return path


if __name__ == "__main__":
    out = Path(sys.argv[1])
    for pool in sys.argv[2:] or [p for p, *_r in PM_PARTS.values()]:
        print(make_sheet(pool, out))
