"""読者特典の原本を個人用の保管場所から読む。公式教材・AIの文脈とは独立。"""
from __future__ import annotations

import hashlib
import json
import os
import re
from pathlib import Path
from urllib.parse import quote

import pymupdf

from .catalog import ROOT

# 翔泳社B-2の論文例は原稿用紙の版面で、各ページの冒頭に行番号の目盛りが入る
ANSWER_RULER = re.compile(r"5 10 15 20")


def default_root() -> Path:
    return Path(os.environ.get("STUDY_READER_MATERIALS", ROOT / "var" / "reader_materials"))


def index_hash(documents: dict) -> str:
    # 確認シートは資料全体のハッシュ・問への対応・ページ数に結び付ける。
    return hashlib.sha256(json.dumps(documents, sort_keys=True, ensure_ascii=False).encode()).hexdigest()


class ReaderMaterials:
    def __init__(self, root: Path | None = None):
        self.root = (root or default_root()).resolve()
        self.documents: dict = {}
        self.issues: list[str] = []
        self._checked: dict[str, tuple] = {}
        self._answer_pages: dict[str, list[int]] = {}
        path = self.root / "index.json"
        if not path.exists():
            return
        try:
            data = json.loads(path.read_text("utf-8"))
            docs = data["documents"]
            if data.get("version") != 1 or not isinstance(docs, dict):
                raise ValueError("unsupported index")
            review = data.get("review")
            if not isinstance(review, dict) or review.get("index_sha256") != index_hash(docs):
                raise ValueError("目視確認記録と索引が一致しません")
            for item_id, entry in docs.items():
                if not isinstance(entry, dict) or not re.fullmatch(r"[0-9a-f]{64}", entry.get("sha256", "")):
                    raise ValueError(f"invalid document: {item_id}")
                if type(entry.get("pages")) is not int or not 1 <= entry["pages"] <= 200:
                    raise ValueError(f"invalid pages: {item_id}")
                if entry.get("file") != entry["sha256"] + ".pdf":
                    raise ValueError(f"invalid filename: {item_id}")
                if not all(isinstance(entry.get(k), str) and entry[k] for k in ("edition", "original_name")):
                    raise ValueError(f"invalid metadata: {item_id}")
            self.documents = docs
        except (ValueError, KeyError, TypeError, AttributeError, OSError) as e:
            self.issues.append(str(e))

    def path(self, item_id: str) -> Path | None:
        entry = self.documents.get(item_id)
        if not entry:
            return None
        path = self.root / entry["file"]
        try:
            if path.resolve().parent != self.root:
                return None
            stat = path.stat()
            signature = (stat.st_size, stat.st_mtime_ns, stat.st_ctime_ns)
            if self._checked.get(item_id) != signature:
                if hashlib.sha256(path.read_bytes()).hexdigest() != entry["sha256"]:
                    return None
                self._checked[item_id] = signature
        except OSError:
            return None
        return path

    def answer_pages(self, item_id: str) -> list[int]:
        """論文例（原稿用紙に書かれた解答例）のページ番号。行番号の目盛り「5 10 15 20」で判定する。

        索引（目視確認済み）は変えず、原本のテキスト層から表示時に求めて原本ハッシュごとに保持する。"""
        path = self.path(item_id)
        if path is None:
            return []
        sha = self.documents[item_id]["sha256"]
        if sha not in self._answer_pages:
            pages = []
            try:
                with pymupdf.open(path) as doc:
                    for i, page in enumerate(doc):
                        if ANSWER_RULER.search(" ".join(page.get_text().split())[:200]):
                            pages.append(i + 1)
            except (RuntimeError, ValueError, OSError):
                pages = []
            self._answer_pages[sha] = pages
        return self._answer_pages[sha]

    def info(self, cid: str, item_id: str) -> dict | None:
        if not self.path(item_id):
            return None
        e = self.documents[item_id]
        base = f"/api/courses/{quote(cid, safe='')}/reader-materials/{quote(item_id, safe='')}"
        return {"publisher": "翔泳社", "label": "翔泳社・読者特典", "provenance": "publisher",
                "edition": e["edition"], "pages": e["pages"], "pdf_url": base + "/pdf",
                "page_url": base + "/pages/", "sha256": e["sha256"],
                "answer_pages": self.answer_pages(item_id) if e.get("part") == "st_pm2" else []}
