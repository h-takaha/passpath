"""根拠ページ（AWS公式ドキュメント）の取得と本文の抽出。

照合を再現できるように、取得した本文は var/gen/pages/ に URL・取得時刻・sha256 と一緒に残す。
AIにWebを読ませず、このツールが取得した本文だけを照合の材料にする。
"""
from __future__ import annotations

import hashlib
import json
import re
from datetime import datetime, timezone
from html.parser import HTMLParser
from pathlib import Path
from urllib.parse import urlsplit

import httpx

ROOT = Path(__file__).resolve().parents[2]
PAGES = ROOT / "var" / "gen" / "pages"
ALLOWED_HOSTS = {"docs.aws.amazon.com", "aws.amazon.com"}
MAX_CHARS = 40000  # 1ページから照合に渡す本文の上限
UA = "study-question-generator/1.0 (personal study tool)"


class PageError(RuntimeError):
    pass


def allowed(url: str) -> bool:
    u = urlsplit(url)
    return u.scheme == "https" and u.hostname in ALLOWED_HOSTS and not u.username and not u.password


class _Text(HTMLParser):
    """本文だけを拾う。AWSドキュメントは main-col-body / main の中が本文。"""
    SKIP = {"script", "style", "noscript", "nav", "header", "footer", "svg", "button", "form"}
    BLOCK = {"p", "li", "tr", "h1", "h2", "h3", "h4", "h5", "h6", "pre", "dt", "dd", "div", "table", "br", "section"}

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.skip = 0
        self.main_depth = 0
        self.main_seen = False
        self.all: list[str] = []
        self.main: list[str] = []

    def handle_starttag(self, tag, attrs):
        a = dict(attrs)
        if tag in self.SKIP:
            self.skip += 1
        if self.main_depth:
            self.main_depth += 1
        elif a.get("id") in ("main-col-body", "main-content") or tag == "main":
            self.main_depth, self.main_seen = 1, True
        if tag in self.BLOCK:
            self._put("\n")

    def handle_endtag(self, tag):
        if tag in self.SKIP and self.skip:
            self.skip -= 1
        if self.main_depth:
            self.main_depth -= 1
        if tag in self.BLOCK:
            self._put("\n")

    def handle_data(self, data):
        if not self.skip:
            self._put(data)

    def _put(self, s):
        self.all.append(s)
        if self.main_depth:
            self.main.append(s)

    def text(self) -> str:
        raw = "".join(self.main if self.main_seen and "".join(self.main).strip() else self.all)
        lines = [re.sub(r"[ \t ]+", " ", ln).strip() for ln in raw.splitlines()]
        return "\n".join(ln for ln in lines if ln)


def extract_text(html: str) -> str:
    p = _Text()
    p.feed(html)
    return p.text()


def _cache_path(url: str) -> Path:
    return PAGES / (hashlib.sha256(url.encode("utf-8")).hexdigest()[:24] + ".json")


def fetch(url: str, refresh: bool = False, client: httpx.Client | None = None) -> dict:
    """{url, final_url, retrieved_at, sha256, text}。許可外のホスト・取得失敗・本文なしは PageError。"""
    if not allowed(url):
        raise PageError(f"根拠に使えないURLです（AWS公式ドキュメントのhttpsだけ）: {url}")
    path = _cache_path(url)
    if path.exists() and not refresh:
        return json.loads(path.read_text("utf-8"))
    own = client is None
    client = client or httpx.Client(follow_redirects=True, timeout=30, headers={"User-Agent": UA})
    try:
        r = client.get(url)
    except httpx.HTTPError as e:
        raise PageError(f"取得できません: {url}（{e}）") from e
    finally:
        if own:
            client.close()
    if r.status_code != 200:
        raise PageError(f"取得できません: {url}（HTTP {r.status_code}）")
    if not allowed(str(r.url)):
        raise PageError(f"許可外のURLへ転送されました: {url} → {r.url}")
    text = extract_text(r.text)
    if len(text) < 200:
        raise PageError(f"本文を取り出せません: {url}")
    page = {"url": url, "final_url": str(r.url), "retrieved_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
            "sha256": hashlib.sha256(text.encode("utf-8")).hexdigest(), "text": text}
    PAGES.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(page, ensure_ascii=False), "utf-8")
    return page


def norm(s: str) -> str:
    """引用の照合用: 空白・引用符・ダッシュの違いを吸収する。"""
    s = s.replace("’", "'").replace("‘", "'").replace("“", '"').replace("”", '"')
    s = s.replace("–", "-").replace("—", "-").replace(" ", " ")
    return re.sub(r"\s+", " ", s).strip().lower()


def quote_in(quote: str, text: str) -> bool:
    q = norm(quote)
    return len(q) >= 20 and q in norm(text)
