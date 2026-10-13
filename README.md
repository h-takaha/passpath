# Study — 資格試験スタディアプリ

複数の資格試験を1つのアプリで学ぶ、個人用の学習コーチ。アプリを開けば「今日やること」が出て、
問題を解く → 理解する → 弱点を見つける → 忘れた頃に復習する → 実力を確かめる、が回るようにする。

最初のコースは **IPA ITストラテジスト試験（ST・2026年度制度）**。

- 科目A-1／A-2（旧午前Ⅰ／Ⅱ）: IPA公式過去問 880問（H21〜R7、全16回分）で演習・復習・模擬試験
- 科目B-1（旧午後Ⅰ）: 記述の練習。提出後に公式解答例（原本）・出題趣旨・採点講評を開示、AIは推定評価
- 科目B-2（旧午後Ⅱ）: 論述の練習。テーマ確認→要求分析→経験選択→構成→執筆→AIフィードバック→改善
- 実務経験ストック（ST固有）: 論述の材料にする自分の経験を登録し、テーマごとに使える経験をAIが提案
- AI家庭教師: 既定はローカルLLM、品質が要る場面だけ Codex CLI を選べる（どちらもAPIキー不要）

## 使い方

稼働: Server Manager 配下（`C:\lab\run\study`、port 8018）。外出先からは Tailscale で
`http://<Tailscale のアドレス>:8018` を開く。PC とスマホで同じ学習記録を使う。

1. トップで資格を選ぶ
2. 「今日の学習」で使える時間（5分／15分／30分／しっかり）を選び「始める」
3. 回答（自信度つき）→ 正誤（IPA公式の正答）→ 間違えたら原因を1タップ → AI解説 → 次へ
4. 閉じても、次に開けば「続きから再開」できる

「今日の学習」は未回答の四択を優先し、新しい年度・問番号順に一通り解き進めます。
未回答だけで予定の問数に足りない場合は、復習で補います。先に復習したいときは「演習」で
「復習期限が来た」などを選べます。変更前に始めたセッションは元の問題列で再開します。

キーボード（PC）: `1`〜`4` / `A`〜`D` 回答、`Z` `X` `C` 自信度、`Enter` / `→` 次へ、`←` 前へ。

AI家庭教師の「図解（Codex）」で理解しきれないときは、隣の「図解（小学生向け）」を押します。
専門知識を前提にせず、身近な例・用語の意味・計算の途中・理由のつながりを丁寧に説明するインフォグラフィックを
Codexで作ります（2〜10分・ChatGPTの利用枠を使用）。2種類は別々に保存され、「作り直す」「削除」もそれぞれに行えます。

AIの解説と2種類の図解では、重要な略語の正式名称・元の語の意味や、キーワードの語源・命名の由来を説明し、
名前と概念を結び付けて学べるようにしています。不確かな由来は「要確認」とします。
すでに会話に表示されている解説・図解へ適用したい場合は「作り直す」を使ってください。

## セットアップ

```powershell
python -m venv .venv
.venv\Scripts\python.exe -m pip install -r requirements.txt      # 稼働に必要なもの
.venv\Scripts\python.exe -m tools.ingest.fetch                   # IPA原本PDFを var/sources へ取得（sha256を台帳と照合）
copy .env.example .env                                           # BASIC_AUTH_PASSWORD を設定
.venv\Scripts\python.exe doctor.py                               # 依存・教材・原本・DB・AI経路の点検
.venv\Scripts\python.exe -m app.main                             # http://127.0.0.1:8018
```

原本PDFは git 管理外（`var/sources/`）。問題の表示は原本PDFから描画するため、`fetch` が必須。
`fetch` は台帳（`content/sources/manifest.json`）の sha256 と一致しないPDFを上書きせず報告する。

### 開発

```powershell
.venv\Scripts\python.exe -m pip install -r requirements-dev.txt
$env:STUDY_DB="var\dev.db"; $env:STUDY_HOST="127.0.0.1"; $env:STUDY_PORT="8118"; $env:BASIC_AUTH_PASSWORD="dev"
.venv\Scripts\python.exe -m app.main
.venv\Scripts\python.exe -m pytest tests                          # 教材の整合性・エンジン・APIの主要フロー
$env:STUDY_URL="http://127.0.0.1:8118"; $env:STUDY_PASS="dev"
.venv\Scripts\python.exe tests\e2e\walkthrough.py var\e2e desktop  # 実ブラウザ（ローカルChrome）で主要フロー
.venv\Scripts\python.exe tests\e2e\walkthrough.py var\e2e mobile   # スマホ幅 390px
.venv\Scripts\python.exe tests\e2e\walkthrough.py var\e2e more     # 演習条件・模試・記述・論述・経験・分析
```

## 教材の取込み（ST）

```powershell
.venv\Scripts\python.exe -m tools.ingest.fetch      # 年度別ページからリンク収集 → PDF取得 → 台帳
.venv\Scripts\python.exe -m tools.ingest.mcq        # 午前Ⅰ・Ⅱ: OCRで「問N」を特定 → 切り抜き範囲 → 正答と突合
.venv\Scripts\python.exe -m tools.ingest.pm         # 午後Ⅰ・Ⅱ: 問ごとのページ・解答例・出題趣旨・採点講評
.venv\Scripts\python.exe -m tools.ingest.sheet <exam> <outdir>     # 切り抜きの目視確認シート
.venv\Scripts\python.exe -m tools.ingest.mcq --record-review [exam] # 目視確認後に範囲ハッシュを記録
.venv\Scripts\python.exe -m tools.ingest.classify   # 分野（中分類）の推定（ローカルLLM）
```

取込みは Windows 内蔵OCR（日本語）を使うため Windows 専用。稼働（表示）には不要。
検証の考え方と結果は `CONTEXT.md`、構成は `DESIGN.md`。

## 資格の追加

`DESIGN.md` の「資格を追加する」を参照。コース定義（`content/courses/*.yaml`）と問題プール
（`content/pools/<pool>/`）を足せば、トップ・ダッシュボード・今日の学習・演習・分析はそのまま使える。

## 環境変数

| 変数 | 既定 | 説明 |
|---|---|---|
| `BASIC_AUTH_USER` / `BASIC_AUTH_PASSWORD` | admin / なし | 未設定なら `/healthz` 以外は 401（fail-closed） |
| `STUDY_HOST` / `STUDY_PORT` | 0.0.0.0 / 8018 | 待受 |
| `STUDY_DB` | `var/study.db` | 学習記録（SQLite） |
| `LOCAL_LLM_DISPATCHER_URL` | `http://127.0.0.1:11435` | ローカルLLM dispatcher |
| `STUDY_LOCAL_MODEL` | `qwen3.5:9b` | ローカルLLMのモデル（画像入力対応のもの） |
| `STUDY_LOCAL_MAX_TOKENS` | 3072 | ローカルLLMの出力の上限。まれな繰り返しの暴走で共通の dispatcher をふさがないため |
| `STUDY_CODEX_TIMEOUT` | 420 | Codex CLI の応答待ち（秒） |
| `STUDY_CODEX_IMAGE_TIMEOUT` | 1200 | Codex の画像生成（図解）の待ち時間（秒）。1枚 2〜10 分かかる |
| `STUDY_AI_IMAGES` | `var/ai_images` | 図解の画像の置き場所（git 管理外） |
| `STUDY_CODEX_MODEL` | gpt-6-luna | Codex のモデルの既定（`-m` で `~/.codex/config.toml` の既定を上書き）。画面で別のモデルを選べる |
| `STUDY_CODEX_EFFORT` | medium | Codex の `model_reasoning_effort` の既定（`-c` で上書き）。画面で変えられる |

## 出典

問題・解答例・出題趣旨・採点講評の著作権はIPA（独立行政法人情報処理推進機構）にある。
IPAは出典の明記を条件に、許諾・使用料なしでの利用を認めている（IPA「試験に関するよくある質問」）。
画面の各問題に「出典：令和7年度 春期 ITストラテジスト試験 午前Ⅱ 問12」の形で表示する。

## Androidへの追加（PWA）

HTTPSで配信したURLをAndroidのChromeで開き、必要な認証を済ませてからメニューの「アプリをインストール」または「ホーム画面に追加」を使います。インストール対応のマニフェストと192/512pxのPNGアイコンを同梱しています。Tailscale経由でもHTTPSのURLが必要で、HTTPのIPアドレス直結とは別にHTTPS配信を設定します。

オンライン利用専用です。Service Workerやオフラインキャッシュは追加せず、PCのサーバーとネットワーク（VPN経由ではTailscale）の接続が必要です。HTTPS配信の設定・稼働環境への反映・Android実機でのインストール、単独ウィンドウ起動、再起動後の認証確認は未実施です。
