# Study — 開発コンテキスト
最終更新: 2026-10-04

## 現在の状態

- 初版（2026-10-04）。コースは IPA ITストラテジスト（ST, 2026年度制度）のみ。
- 2026年度のST: CBT方式・前期。科目A群（A-1/A-2）2026-10-17〜10-27、科目B群（B-1/B-2）2026-11-11〜11-23
  （IPA「令和8年度 実施予定」「CBT方式での実施について」、2026-10-04確認）。現行制度は2026年度で終わり、
  2027年度から新制度へ移行予定（IPA ST区分ページ）。
- 開発確認は dev 8118 / 別DB。
- 配布状況（2026-10-05）: GitHub private `h-takaha/study`。global post-commit hook で commit は自動 push され、
  agent-ops の `autodeploy.json`（`"restart": "server-manager", "serverManagerName": "study"`, agent-ops PR #139）により
  push すると稼働 clone `C:\lab\run\study` へ自動 deploy（停止→pull→再起動）される。`*.md` だけの変更は再起動しない。
  Server Manager 登録済み（server-manager PR #31、port 8018、`auto_start: false`＝PC再起動後は手動起動）。
  Tailscale `http://<Tailscale のアドレス>:8018`。原本PDFは稼働 clone の `var\sources` へコピー済み（160/160、sha256一致）。
  稼働 clone で `tools.ingest.fetch` は実行しない（tracked の manifest.json を書き直し、clone を dirty にし得る）。
- 未対応（server-manager 側の判断）: tools.json に `post_update` が無いため、requirements.txt を変えても自動 deploy で
  pip install は走らない。依存を足すときは稼働 clone で手動 install するか、post_update を追加する。

## 教材の取込み結果（2026-10-04）

| プール | 年度 | 問題 | 検証 |
|---|---|---|---|
| ipa-koudo-am1（A-1） | H21〜R7 の16回（R2はST未実施） | 480問 | 全問 verified |
| ipa-st-am2（A-2） | 同上 | 400問 | 全問 verified |
| ipa-st-pm1（B-1） | 同上 | 62問（R6以降は3問、R5までは4問） | 全問 verified |
| ipa-st-pm2（B-2） | 同上 | 46問（R5まで3問、R6以降は2問） | 全問 verified |

- STは H21〜R1 が秋期、R3以降が春期。R2はコロナで中止（年度ページにSTのPDFなし）。
- 原本PDF 160文書。問題冊子はすべて**画像のみ**（テキスト層なし）。解答例・出題趣旨・採点講評はテキスト層あり。
  ただし `2022r04h_koudo_am1_ans` だけ画像のみ → 目視転記（OCRで判読できた11問は全一致）。
- 四択の「問N」見出しは OCR で 862/880 を直接読め、残り18問は前後位置から補完。全880問を確認シートで目視確認済み。
- B-2 の字数: 全年度「ア 800字以内／イ 800〜1,600字／ウ 600〜1,200字」。**R7 から設問アが「400字以上800字以内」**
  （原本で確認）。2026年度CBTでの字数は未確認。
- 正答の独立確認（実際に解いて一致）: R7 午前Ⅱ 問1・問4、H25 午前Ⅱ 問12。

## 開発経緯・設計判断

- **問題は画像で表示する**: 問題冊子がスキャン画像のため、テキスト化はOCR頼みになり「問題文を変更しない」を保証できない。
  原本PDFの範囲描画を正とし、OCRテキストは「機械読取」と明示した補助（検索・AIの文脈・スマホでの読み上げ代わり）に限定。
- **AIには画像を渡す**: 四択の解説では、OCRテキストではなく原本の切り抜き画像を qwen3.5:9b（vision）/ Codex に渡す。
- **分野は推定**: IPAの解答例に分野は無い。ローカルLLMで「問われている概念（topic）」を抽出 → topic を中分類へ当てる2段階にし、
  冊子内の出題順制約（DP）で補正。OCR本文を直接23分類させると第1候補が「04 システム構成要素」等に偏った（実測）。
  ST午前Ⅱはストラテジ系（17〜23）が先、セキュリティ等が後ろに並ぶ（R7 問23〜25）ので、プール別の並び順を持つ。
- **B-1の解答例も原本表示**: 古い年度の解答例は表組みで、テキスト抽出だとセル順が崩れる（例: H28 問2 設問1(2)）。
  表示は解答例PDFの問ブロックを描画し、抽出テキストは入力欄の構成とAIの文脈にだけ使う。
- **模試の短縮版は100点換算**。本番と同じ問数のときだけIPA配点（A-1 3.4点、A-2 4点）。

## 既知の注意点・ハマりポイント

- **/Rotate 付きPDF**: H24・H25 の冊子と H26〜H28・R1 の午後冊子は /Rotate 90/270。OCR座標（表示座標）は
  `Page.get_pixmap(clip=...)` にそのまま渡せる。`Page.show_pdf_page(clip=...)` は未回転座標を取るので使わない（確認シートが崩れた）。
- **Windows OCR に透明背景を渡すと全面黒**になり何も読めない。白地で描いてから alpha を足す（`tools/ingest/ocr.py`）。
- **OCRの見出し誤読**: 「問1 8」（空白混入）、「問1の」（0→の）、「問囲」「問純」（十の位の0）、「問4 2次元配列」（本文の数字が続く）。
  番号候補を複数持たせ、出現順で決める（`tools/ingest/mcq.py`）。
- **ネイティブ `Element.append` に配列や null を渡すと文字列化される**。フロントの追加は必ず `core.js` の `add` / `fill`。
- **pwsh 7 から WinRT 型は使えない**（Windows PowerShell 5.1 か Python の winrt パッケージを使う）。
- **Claude in Chrome が未接続の環境では**、E2E は Playwright + ローカルChrome（`channel="chrome"`）で行う（`tests/e2e/walkthrough.py`）。
- Codex の応答は1回 約1分（R7 午前Ⅱ 問4 の解説で67秒）。ローカルLLMは画像つきで約30〜40秒。
