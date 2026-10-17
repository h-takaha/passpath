"""開発8118・dev.dbでB-1提出後/B-2任意の読者特典をPC幅とスマホ幅で確認。

  STUDY_PASS=dev python tests/e2e/reader_materials.py
実際の取り込み済みPDFを使用。AIは呼ばない。開発用の答案・論文を作成する。
"""
import os
from pathlib import Path
from urllib.parse import urlsplit

from playwright.sync_api import expect, sync_playwright

URL = os.environ.get("STUDY_URL", "http://127.0.0.1:8118")
OUT = Path("var/reader-e2e")
B1 = "ipa:2022r04h:st:pm1:q2"


def run():
    parsed = urlsplit(URL)
    assert parsed.hostname in ("localhost", "127.0.0.1") and parsed.port == 8118, "開発8118専用"
    OUT.mkdir(parents=True, exist_ok=True)
    with sync_playwright() as pw:
        browser = pw.chromium.launch(channel="chrome", headless=True)
        for mode, width in (("desktop", 1280), ("mobile", 390)):
            context = browser.new_context(viewport={"width": width, "height": 900}, locale="ja-JP",
                                          http_credentials={"username": "admin", "password": os.environ["STUDY_PASS"]})
            page = context.new_page()
            errors = []
            page.on("pageerror", lambda e: errors.append(str(e)))
            page.on("console", lambda m: errors.append(m.text) if m.type == "error" else None)
            # 同じ問題の新しい答案で、過去の提出に影響されず非表示を確かめる。
            r = context.request.post(URL + f"/api/courses/ipa-st/written/{B1}/retry")
            assert r.ok
            page.goto(URL + "/c/ipa-st/written")
            expect(page.get_by_text("📘 翔泳社解説あり", exact=True)).to_have_count(30)
            page.goto(URL + f"/c/ipa-st/written/{B1}")
            if mode == "mobile":
                page.get_by_role("button", name="解答", exact=True).click()
            expect(page.locator(".reader-material")).to_have_count(0)
            page.get_by_role("button", name="提出して解答例だけ見る", exact=True).click()
            ref = page.locator(".reader-material")
            expect(ref).to_have_count(1)
            assert not ref.evaluate("e => e.open")
            expect(ref.locator("img")).to_have_count(0)
            ref.locator("summary").click()
            page.wait_for_function("document.querySelector('.reader-material img')?.naturalWidth > 0")
            expect(ref.get_by_text("1 / 26ページ", exact=True)).to_be_visible()
            ref.get_by_role("button", name="次のページ", exact=True).click()
            expect(ref.get_by_text("2 / 26ページ", exact=True)).to_be_visible()
            ref.get_by_label("解説のページを選ぶ").select_option("26")
            page.wait_for_function("document.querySelector('.reader-material img')?.complete && document.querySelector('.reader-material img').naturalWidth > 0")
            ref.locator("summary").evaluate("e => e.scrollIntoView({block: 'start'})")
            page.screenshot(path=str(OUT / f"{mode}-written.png"))
            assert context.request.get(URL + ref.get_by_role("link").get_attribute("href")).body().startswith(b"%PDF")
            page.get_by_role("button", name="この問題をもう一度解く", exact=True).click()
            expect(page.locator(".reader-material")).to_have_count(0)

            page.goto(URL + "/c/ipa-st/essays")
            expect(page.get_by_text("📘 翔泳社解説あり", exact=True)).to_have_count(20)
            row = page.locator(".item-row").filter(has=page.get_by_text("令和4年度 春期 問2", exact=True))
            row.get_by_role("button").click()
            ref = page.locator(".reader-material")
            expect(ref).to_have_count(1)
            assert not ref.evaluate("e => e.open")
            ref.locator("summary").click()
            ref.get_by_label("解説のページを選ぶ").select_option("11")
            page.wait_for_function("document.querySelector('.reader-material img')?.complete && document.querySelector('.reader-material img').naturalWidth > 0")
            page.get_by_role("button", name="2. 設問要求の分析", exact=True).click()
            assert ref.evaluate("e => e.open")
            expect(ref.get_by_text("11 / 14ページ", exact=True)).to_be_visible()
            ref.locator("summary").evaluate("e => e.scrollIntoView({block: 'start'})")
            page.screenshot(path=str(OUT / f"{mode}-essay.png"))
            assert page.evaluate("document.documentElement.scrollWidth <= window.innerWidth"), "横はみ出し"
            assert not errors, errors
            print(f"{mode}: B1=30, B2=20, submit/retry/pages/PDF/stage-preservation passed, console errors=0")
            context.close()
        browser.close()


if __name__ == "__main__":
    run()
