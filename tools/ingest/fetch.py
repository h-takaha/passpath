"""IPA公式の年度別ページからST・SC（支援士）と高度共通午前ⅠのPDFを集め、出典台帳(manifest)を作る。

PDF本体は var/sources/ にキャッシュし（git管理外）、manifest には URL・sha256・取得日時を残す。
取得し直したPDFの sha256 が台帳と食い違う場合は、上書きせずに報告する（IPA側の差し替え検知）。
"""
from __future__ import annotations

import hashlib
import json
import re
import sys
from datetime import datetime, timezone
from pathlib import Path

import httpx

from .common import EXAM_RE

ROOT = Path(__file__).resolve().parents[2]
CACHE = ROOT / "var" / "sources"
MANIFEST = ROOT / "content" / "sources" / "manifest.json"

BASE = "https://www.ipa.go.jp"
INDEX_PAGES = [
    "2025r07", "2024r06", "2023r05", "2022r04", "2021r03", "2020r02", "2019h31",
    "2018h30", "2017h29", "2016h28", "2015h27", "2014h26", "2013h25", "2012h24",
    "2011h23", "2010h22", "2009h21",
]
# 2019r01a_st_am2_qs.pdf → exam=2019r01a, part=st_am2, kind=qs。SCは令和5年度秋期から午後が1つ（sc_pm）
PDF_RE = re.compile(rf"/(?P<exam>{EXAM_RE})_(?P<part>st_am2|st_pm1|st_pm2|sc_am2|sc_pm1|sc_pm2|sc_pm|koudo_am1)"
                    r"_(?P<kind>qs|ans|cmnt)\.pdf$")
SC_FROM = "2016"  # SCは平成28年度から取り込む（利用者の決定 2026-12-05）


def scrape() -> dict[str, str]:
    """URL を doc_id (例: 2019r01a_st_am2_qs) に対応付けて返す。"""
    found: dict[str, str] = {}
    with httpx.Client(follow_redirects=True, timeout=60) as client:
        for page in INDEX_PAGES:
            html = client.get(f"{BASE}/shiken/mondai-kaiotu/{page}.html").text
            for href in re.findall(r'href="([^"]+\.pdf)"', html):
                m = PDF_RE.search(href)
                if m:
                    found[f"{m['exam']}_{m['part']}_{m['kind']}"] = BASE + href if href.startswith("/") else href
    # 午前Ⅰは高度共通なので、STが実施された期のものだけを残す（SCは科目A-1免除の予定で取らない）
    st_exams = {k.split("_")[0] for k in found if "_st_" in k}
    return {k: v for k, v in found.items()
            if ("_koudo_" in k and k.split("_")[0] in st_exams) or "_st_" in k or ("_sc_" in k and k >= SC_FROM)}


def main() -> int:
    CACHE.mkdir(parents=True, exist_ok=True)
    MANIFEST.parent.mkdir(parents=True, exist_ok=True)
    old = json.loads(MANIFEST.read_text("utf-8")) if MANIFEST.exists() else {"documents": {}}
    docs = old["documents"]
    urls = scrape()
    conflicts = []
    with httpx.Client(follow_redirects=True, timeout=120) as client:
        for doc_id, url in sorted(urls.items()):
            path = CACHE / f"{doc_id}.pdf"
            if not path.exists():
                path.write_bytes(client.get(url).raise_for_status().content)
            sha = hashlib.sha256(path.read_bytes()).hexdigest()
            prev = docs.get(doc_id)
            if prev and prev["sha256"] != sha:
                conflicts.append(doc_id)
                continue
            if not prev:
                docs[doc_id] = {
                    "url": url,
                    "sha256": sha,
                    "retrieved_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
                    "publisher": "IPA",
                }
    old["documents"] = dict(sorted(docs.items()))
    MANIFEST.write_text(json.dumps(old, ensure_ascii=False, indent=1) + "\n", "utf-8")
    print(f"documents: {len(docs)}  exams: {len({k.split('_')[0] for k in docs})}")
    if conflicts:
        print("sha256 mismatch (not overwritten):", conflicts)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
