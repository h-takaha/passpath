"""開発8118でB-2の模範解答（翔泳社の論文例）画面をPC幅とスマホ幅で確認。読み取りのみ（答案・論文を作らない）。

  STUDY_PASS=dev python tests/e2e/model_answers.py
実際の取り込み済みPDFを使用。AIは呼ばない。
"""
import os
from pathlib import Path
from urllib.parse import urlsplit

from playwright.sync_api import expect, sync_playwright

URL = os.environ.get("STUDY_URL", "http://127.0.0.1:8118")
OUT = Path("var/model-answers-e2e")


def loaded(page, n):
    # 遅延読み込みなので1枚ずつ表示位置へ送って読み込みを待つ
    imgs = page.locator("img.reader-page")
    expect(imgs).to_have_count(n)
    for k in range(n):
        imgs.nth(k).scroll_into_view_if_needed()
        page.wait_for_function("i => i.complete && i.naturalWidth > 0", arg=imgs.nth(k).element_handle())
    page.wait_for_function(
        f"[...document.querySelectorAll('img.reader-page')].length === {n} && "
        "[...document.querySelectorAll('img.reader-page')].every(i => i.complete && i.naturalWidth > 0)")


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
            page.goto(URL + "/c/ipa-st")
            page.evaluate("localStorage.clear()")
            page.reload()
            page.get_by_role("link", name="模範解答", exact=True).click()
            expect(page.get_by_role("heading", level=1)).to_contain_text("模範解答")
            select = page.get_by_label("問題を選ぶ")
            expect(select.locator("option")).to_have_count(20)
            expect(page.get_by_role("heading", level=2)).to_contain_text("令和4年度 春期 問2")
            loaded(page, 4)
            expect(page.locator("figure.setsumon img")).to_have_count(3)
            review = page.locator("details.ipa-review")
            assert review.evaluate("e => e.open")
            expect(review.get_by_text("出題趣旨", exact=True)).to_be_visible()
            expect(review.get_by_text("採点講評（この問）", exact=True)).to_be_visible()
            assert page.evaluate("document.documentElement.scrollWidth <= innerWidth"), "横スクロールが出る"
            page.evaluate("scrollTo(0, 0)")
            page.screenshot(path=str(OUT / f"{mode}-answer.png"))

            page.get_by_role("button", name="全ページ", exact=True).click()
            loaded(page, 14)
            page.get_by_role("button", name="論文例だけ", exact=True).click()

            page.get_by_role("button", name="読了にして次の問 →", exact=True).click()
            expect(page.get_by_text("読了 1 / 20問", exact=True)).to_be_visible()
            assert "item=ipa%3A2021r03h%3Ast%3Apm2%3Aq2" in page.url
            page.reload()  # 最後に見た問と読了の印は端末に残る
            expect(page.get_by_text("読了 1 / 20問", exact=True)).to_be_visible()
            expect(select).to_have_value("1")
            if mode == "desktop":
                page.keyboard.press("ArrowLeft")
                expect(select).to_have_value("0")

            # 論述一覧の行から、その問の模範解答へ直接入れる
            page.goto(URL + "/c/ipa-st/essays")
            expect(page.get_by_text("📘 翔泳社解説あり", exact=True)).to_have_count(20)
            row = page.locator(".item-row").filter(has=page.get_by_text("平成22年度 秋期 問1", exact=True))
            row.get_by_role("link", name="模範解答を読む").click()
            expect(page.get_by_role("heading", level=2)).to_contain_text("平成22年度 秋期 問1")
            loaded(page, 4)
            assert not errors, errors
            context.close()
        browser.close()
    print("OK", OUT)


if __name__ == "__main__":
    run()
