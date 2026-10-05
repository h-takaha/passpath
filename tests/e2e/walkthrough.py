"""実ブラウザ（ローカルのChrome）で主要な利用フローを通す確認スクリプト。

  STUDY_URL=http://127.0.0.1:8118 STUDY_USER=admin STUDY_PASS=... python tests/e2e/walkthrough.py <shots_dir> [desktop|mobile]

開発サーバー（別DB）に対して実行する。画面ごとにスクリーンショットを保存し、コンソールエラーを集計する。
AIの応答待ちは行わない（AIは別途、APIで確認する）。
"""
from __future__ import annotations

import os
import re
import time
import sys
from pathlib import Path

from playwright.sync_api import expect, sync_playwright

URL = os.environ.get("STUDY_URL", "http://127.0.0.1:8118")
CRED = {"username": os.environ.get("STUDY_USER", "admin"), "password": os.environ.get("STUDY_PASS", "")}


def run(out: Path, mode: str) -> int:
    out.mkdir(parents=True, exist_ok=True)
    errors: list[str] = []
    with sync_playwright() as p:
        browser = p.chromium.launch(channel="chrome", headless=True)
        if mode == "mobile":
            ctx = browser.new_context(http_credentials=CRED, viewport={"width": 390, "height": 844}, device_scale_factor=2,
                                      is_mobile=True, has_touch=True, locale="ja-JP")
        else:
            ctx = browser.new_context(http_credentials=CRED, viewport={"width": 1280, "height": 860}, locale="ja-JP")
        page = ctx.new_page()
        page.on("console", lambda m: errors.append(f"console.{m.type}: {m.text}") if m.type in ("error", "warning") else None)
        page.on("pageerror", lambda e: errors.append(f"pageerror: {e}"))
        shot = lambda name: page.screenshot(path=str(out / f"{mode}_{name}.png"), full_page=True)

        # 1. トップ
        page.goto(URL + "/")
        expect(page.get_by_text("ITストラテジスト試験").first).to_be_visible()
        shot("01_home")
        # 2. コースのダッシュボード
        page.get_by_text("ITストラテジスト試験").first.click()
        expect(page.get_by_role("heading", name="今日の学習")).to_be_visible()
        page.wait_for_selector(".plan-block")
        shot("02_course")
        # 3. 今日の学習（5分）を始める
        page.get_by_role("button", name="5分", exact=True).click()
        page.wait_for_timeout(500)
        page.get_by_role("button", name="始める").first.click()
        page.wait_for_selector("img.qimg")
        page.wait_for_function("document.querySelector('img.qimg').naturalWidth > 0")
        shot("03_question")
        # 4. 回答（わざと誤答を含める: 正答以外の選択肢を選ぶため、まず1問目は「ア」）
        page.get_by_role("button", name="自信なし").click()
        page.get_by_role("button", name="選択肢ア").click()
        page.wait_for_selector(".result")
        result_text = page.locator(".result .big").inner_text()
        if result_text == "不正解":
            page.get_by_role("button", name="用語の混同").click()
        shot("04_answered")
        # 5. テキスト表示の切替
        page.get_by_role("button", name=re.compile("テキストで表示")).click()
        expect(page.locator(".ocr-text")).to_be_visible()
        page.get_by_role("button", name="原本画像で表示").click()
        # 6. 次へ → 2問目に回答してから、リロードして再開できるか
        page.get_by_role("button", name=re.compile("次へ")).click()
        page.wait_for_function("document.querySelector('img.qimg') && document.querySelector('img.qimg').naturalWidth > 0")
        page.keyboard.press("2")
        page.wait_for_selector(".result")
        url = page.url
        page.reload()
        page.wait_for_selector("img.qimg")
        pos = page.locator(".player .small.muted").first.inner_text()
        print("resume position after reload:", pos, "url:", url)
        shot("05_resumed")
        # 7. トップに「続きから」が出ているか
        page.goto(URL + "/")
        expect(page.get_by_text("続きから").first).to_be_visible()
        shot("06_home_resume")
        browser.close()
    print(f"[{mode}] console errors/warnings: {len(errors)}")
    for e in errors:
        print("  ", e)
    return 1 if any(e.startswith(("pageerror", "console.error")) for e in errors) else 0




def run_more(out: Path) -> int:
    """演習条件・模試・記述・論述・実務経験・分析・教材ページ（デスクトップ）。"""
    errors: list[str] = []
    with sync_playwright() as p:
        browser = p.chromium.launch(channel="chrome", headless=True)
        ctx = browser.new_context(http_credentials=CRED, viewport={"width": 1280, "height": 860}, locale="ja-JP")
        page = ctx.new_page()
        page.on("console", lambda m: errors.append(f"console.{m.type}: {m.text}") if m.type in ("error", "warning") else None)
        page.on("pageerror", lambda e: errors.append(f"pageerror: {e}"))
        page.on("dialog", lambda d: d.accept())
        shot = lambda name: page.screenshot(path=str(out / f"more_{name}.png"), full_page=True)

        # 演習の条件
        page.goto(URL + "/c/ipa-st/practice?subject=A2")
        page.wait_for_selector("text=出題する問題")
        shot("01_practice")
        page.get_by_role("button", name="5", exact=True).click()
        page.get_by_role("button", name=re.compile("問を始める")).click()
        page.wait_for_selector("img.qimg")
        # 模試（短縮）
        page.goto(URL + "/c/ipa-st/mock?subject=A2")
        page.get_by_text("短縮版").click()
        page.get_by_role("button", name="開始する").click()
        page.wait_for_selector("#timer")
        for k in "1234123":
            page.keyboard.press(k)
            page.wait_for_timeout(250)
        shot("02_mock_running")
        page.get_by_role("button", name="採点する").click()
        page.wait_for_selector("text=模擬試験の結果")
        shot("03_mock_result")
        # 記述
        page.goto(URL + "/c/ipa-st/written")
        page.wait_for_selector(".item-rows")
        page.locator(".item-row:has-text(\"未着手\") a").first.click()
        page.wait_for_selector(".pages img")
        page.locator(".pane.answer textarea").first.fill("迅速に市場参入する必要があるから")
        page.wait_for_selector("text=保存済み", timeout=10000)
        shot("04_written")
        page.get_by_role("button", name="提出して解答例だけ見る").click()
        page.wait_for_selector("text=解答例・解答の要点（原本）")
        page.wait_for_function("[...document.querySelectorAll('.block-official img')].every(i => i.naturalWidth > 0)")
        page.get_by_role("button", name="○ 書けた").first.click()
        shot("05_written_revealed")
        # 実務経験
        page.goto(URL + "/c/ipa-st/x/st_experience")
        page.get_by_role("button", name="＋ 経験を登録").click()
        page.get_by_placeholder(re.compile("販売管理システム刷新")).fill("（テスト）受注業務のシステム刷新")
        page.locator("label.field:has-text('組織の課題') textarea").fill("受注処理の遅れで機会損失が出ていた")
        page.get_by_role("button", name="保存").click()
        page.wait_for_selector("text=（テスト）受注業務のシステム刷新")
        shot("06_experience")
        # 論述
        page.goto(URL + "/c/ipa-st/essays")
        page.wait_for_selector(".item-rows")
        page.get_by_role("button", name="始める").first.click()
        page.wait_for_selector(".stepper")
        page.get_by_role("button", name=re.compile("次へ: 設問要求の分析")).click()
        page.locator("label.field:has-text('設問アが求めていること') textarea").fill("背景にある経営上の課題")
        page.get_by_role("button", name=re.compile("次へ: 経験の選択")).click()
        page.wait_for_selector("text=（テスト）受注業務のシステム刷新")
        page.locator("input[type=checkbox]").first.check()
        shot("07_essay_experience")
        page.get_by_role("button", name=re.compile("次へ: 構成")).click()
        page.get_by_role("button", name=re.compile("次へ: 執筆")).click()
        page.locator("label.field:has-text('設問ア') textarea").fill("私が携わったのは、" * 30)
        page.wait_for_selector("text=保存済み", timeout=10000)
        page.get_by_role("button", name="版を保存").click()
        page.locator("label.field:has-text('設問ア') textarea").fill("私が携わったのは、" * 30 + "追記した文。")
        shot("08_essay_write")
        page.locator(".stepper button", has_text="改善").click()
        page.wait_for_selector(".diff")
        shot("09_essay_revise")
        # 分析と教材
        page.goto(URL + "/c/ipa-st/history")
        page.wait_for_selector("text=回答の履歴")
        shot("10_history")
        page.goto(URL + "/content")
        page.wait_for_selector("text=教材と出典")
        shot("11_content")
        browser.close()
    print(f"[more] console errors/warnings: {len(errors)}")
    for e in errors:
        print("  ", e)
    return 1 if any(e.startswith(("pageerror", "console.error")) for e in errors) else 0




def run_ai(out: Path) -> int:
    """AI解説の保存と図: 間違えて解説（図つき）を作る → 別セッションで同じ問題を解くと、AIを呼ばずに保存済みが出る。
    実際のローカルLLMを使う（1回目に数十秒かかる）。"""
    errors: list[str] = []
    item = "ipa:2025r07h:st:am2:q04"  # 正答 ア
    with sync_playwright() as p:
        browser = p.chromium.launch(channel="chrome", headless=True)
        ctx = browser.new_context(http_credentials=CRED, viewport={"width": 1280, "height": 900}, locale="ja-JP")
        page = ctx.new_page()
        page.on("console", lambda m: errors.append(f"console.{m.type}: {m.text}") if m.type in ("error", "warning") else None)
        page.on("pageerror", lambda e: errors.append(f"pageerror: {e}"))
        req = ctx.request

        def solve_wrong_once():
            sid = req.post(URL + "/api/courses/ipa-st/practice", data={"subject": "A2", "exam": "2025r07h", "count": 25,
                                                                       "order": "number"}).json()["session_id"]
            s = req.get(URL + f"/api/sessions/{sid}").json()
            idx = [i["id"] for i in s["items"]].index(item)
            req.post(URL + f"/api/sessions/{sid}/cursor", data={"cursor": idx})
            page.goto(URL + f"/c/ipa-st/s/{sid}")
            page.wait_for_selector("img.qimg")
            page.get_by_role("button", name="選択肢イ").click()
            page.wait_for_selector(".result")
            return time.time()

        # 1回目: ローカルLLMが解説を作り（「なぜ間違えた？」は自動では頼まない）、図解（Codex）を頼む
        t0 = solve_wrong_once()
        page.wait_for_function("document.querySelectorAll('.ai-msg .block-ai .md').length >= 1", timeout=300000)
        page.wait_for_timeout(1500)  # 自動の依頼が他に出ないことを確かめる
        auto_mistake = page.locator(".ai-msg.user", has_text="なぜ間違えた").count()
        page.get_by_role("button", name="図解（Codex）").click()
        # 図解は Codex の画像生成（1件 2〜10 分）。画像が出るか、作れずに図で代替表示されるまで待つ
        page.wait_for_function("!!document.querySelector('.ig-image img, .ai-msg .infographic') || [...document.querySelectorAll('.ai-msg .notice')].some(n => n.textContent.includes('失敗'))", timeout=1_200_000)
        page.wait_for_function("!document.querySelector('.ai-panel .spinner')", timeout=60000)
        first = time.time() - t0
        rendered = page.locator(".ig-image img").count()
        if rendered:
            page.wait_for_function("document.querySelector('.ig-image img').naturalWidth > 0", timeout=30000)
        print("[ai] 図解:", "画像" if rendered else "画像なし（図で代替）", page.locator(".ig-text .ig-kind").all_inner_texts())
        page.screenshot(path=str(out / "ai_01_first.png"), full_page=True)
        # 2回目: 別セッションで同じ問題 → 保存済みが即座に出る
        t1 = solve_wrong_once()
        page.wait_for_selector(".ig-image img", timeout=15000)
        page.wait_for_function("document.querySelectorAll('.badge.saved').length >= 2", timeout=15000)
        second = time.time() - t1
        saved = page.locator(".badge.saved").count()
        page.screenshot(path=str(out / "ai_02_second.png"), full_page=True)
        browser.close()
    print(f"[ai] 1回目 {first:.0f}s（図解の画像 {rendered}枚）/ 2回目 {second:.1f}s（保存済み {saved}件）")
    print(f"[ai] 自動で頼んだ「なぜ間違えた？」: {auto_mistake}件（0であること）")
    print(f"[ai] console errors/warnings: {len(errors)}")
    for e in errors:
        print("  ", e)
    return 1 if any(e.startswith(("pageerror", "console.error")) for e in errors) or not saved or auto_mistake else 0


if __name__ == "__main__":
    mode = sys.argv[2] if len(sys.argv) > 2 else "desktop"
    runners = {"more": run_more, "ai": run_ai}
    sys.exit(runners[mode](Path(sys.argv[1])) if mode in runners else run(Path(sys.argv[1]), mode))
