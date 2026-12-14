# passpath — 資格試験スタディアプリ

合格（pass）までの道（path）を、毎日の演習と忘れた頃の復習でたどる。

複数の資格試験を1つのアプリで学ぶ、個人用の学習コーチ。アプリを開けば「今日やること」が出て、
問題を解く → 理解する → 弱点を見つける → 忘れた頃に復習する → 実力を確かめる、が回るようにする。

最初のコースは **IPA ITストラテジスト試験（ST・2026年度制度）**。
2つ目の **AWS Certified Solutions Architect – Associate（SAA-C03）** は、本番の問題が非公開のためAI生成問題で学ぶ
（根拠ページとの照合と、別のAIによる点検を経たものだけ出題。問題は `tools.generate.saa` で作る。`docs/aws-saa.md`）。
3つ目の **IPA 情報処理安全確保支援士試験（SC）** は、H28〜R7 の IPA 公式過去問（春秋の年2回、全19回）で学ぶ。
科目A-2（旧午前Ⅱ）475問と、科目B（記述）として R5秋以降の午後・R5春までの午後Ⅰ・午後Ⅱを出す。
科目A-1 は ST と共通の高度午前Ⅰプールを参照する（免除の設定あり）。解答後の解説・図解・記述の開示は ST と同じ。
平成28年度は前身の情報セキュリティスペシャリスト試験で、出典もその名前で表示する。
ほかの **IPA 高度試験7区分**（SA・PM・NW・ES・SM・AU・DB）と **応用情報技術者試験（AP）** も、H28〜R7 の
IPA 公式過去問で同じように学ぶ（コース `ipa-sa` … `ipa-db`、`ipa-ap`）。高度は科目A-1（共通の午前Ⅰ、免除の設定あり）・
A-2（午前Ⅱ 25問）・B-1（午後Ⅰ 記述）・B-2（午後Ⅱ。SA・PM・SM・AU・ES は論述、NW・DB は記述）。
ES の午後Ⅱは R4秋まで記述（B-1の練習に回す）、R5秋から論述。AP は科目A（午前 80問）・科目B（午後 11問中5問・記述）。
いずれも2027年度から新制度のため、実施期間（exam_windows）は空。

- 科目A-1／A-2（旧午前Ⅰ／Ⅱ）: IPA公式過去問 880問（H21〜R7、全16回分）で演習・復習・模擬試験
- 科目B-1・B-2の回答欄には、その欄で答える設問を原本の切り抜きで並べる（B-1は設問1・2…ごと、B-2は設問ア・イ・ウごと）
- 科目B-1（旧午後Ⅰ）: 記述の練習。提出後に公式解答例（原本）・出題趣旨・採点講評を開示、AIは推定評価
- 科目B-2（旧午後Ⅱ）: 論述の練習。テーマ確認→要求分析→経験選択→構成→執筆→AIフィードバック→改善
- 実務経験ストック（ST固有）: 論述の材料にする自分の経験を登録し、テーマごとに使える経験をAIが提案
- AI家庭教師: 既定はローカルLLM、品質が要る場面だけ Codex CLI を選べる（どちらもAPIキー不要）

## 使い方

作者の環境では常駐用の clone を port 8018 で動かし、外出先からは VPN（Tailscale）経由で開いて、
PC とスマホで同じ学習記録を使っている。

1. トップで資格を選ぶ
2. 「今日の学習」で使える時間（5分／15分／30分／しっかり）を選び「始める」
3. 回答（自信度つき）→ 正誤（IPA公式の正答）→ 間違えたら原因を1タップ → AI解説 → 次へ
4. 閉じても、次に開けば「続きから再開」できる

「今日の学習」は**図解生成済み・未回答の四択だけ**を、新しい年度・問番号順に出題します。
通常／小学生向けのどちらかの画像があれば対象です。足りない場合は問数を減らし、対象がなければ
図解の準備待ちと表示します。復習は「演習」で「復習期限が来た」などを選べます。
変更前に始めたセッションは元の問題列で再開します。

キーボード（PC）: `1`〜`4` / `A`〜`D` 回答、`Z` `X` `C` 自信度、`Enter` / `→` 次へ、`←` 前へ。

AI家庭教師の「図解（Codex）」で理解しきれないときは、隣の「図解（小学生向け）」を押します。
専門知識を前提にせず、身近な例・用語の意味・計算の途中・理由のつながりを丁寧に説明するインフォグラフィックを
Codexで作ります（2〜10分・ChatGPTの利用枠を使用）。2種類は別々に保存され、「作り直す」「削除」もそれぞれに行えます。

AIの解説と2種類の図解では、重要な略語の正式名称・元の語の意味や、キーワードの語源・命名の由来を説明し、
名前と概念を結び付けて学べるようにしています。不確かな由来は「要確認」とします。
すでに会話に表示されている解説・図解へ適用したい場合は「作り直す」を使ってください。
保存済みの図解画像はプロンプトの版が変わっても再利用します。

### 図解をまとめて準備する

`tools.generate_infographics` は既存のStudy APIを使い、図解のない未回答問題から通常の図解を1問ずつ作ります。
DBは読み取り専用で参照し、生成と保存はサーバーの通常経路で行います。教材と回答履歴は変更しません。
古い版・小学生向けを含め画像が残る問題は除外します。ChatGPTの利用枠を使用します。

```powershell
# まず対象確認。DBと画像は対象サーバーの実際の保存先を指定する
.venv\Scripts\python.exe -m tools.generate_infographics --db var\dev.db --images var\ai_images --limit 50
# --run と、対象サーバーのBasic認証を定義したファイルを指定すると生成開始
.venv\Scripts\python.exe -m tools.generate_infographics --db var\dev.db --images var\ai_images --limit 50 --env-file .env --run
```

`--subject A2` のように科目を絞れます（科目A-1を免除する資格で午前Ⅰを除くときなど。複数指定可）。
記述式の科目Bは `--subject B` で、問ごとに図解を作ります（未指定のときは四択だけ）。
既定の接続先は開発用8118。稼働環境を対象にする場合は `--url`・`--db`・`--images`・`--env-file` を合わせます。
結果は `var/infographic-batch.json` に残します（`--report` で変更可能）。中断時は同じ引数に `--resume` を足すと
同じ問題列を再開し、作成中なら同じメッセージを待ちます。送信エラーの自動再送や生成エラーの自動再試行はしません。
さらに準備するときは別の `--report` を指定して次の50問を選べます。

### 公開図解（作った図解を分け合う）

図解を開くと、手元に保存済みが無ければ、自分で作る前に**公開図解**を探します。見つかれば ChatGPT の利用枠を使わずに表示します。
公開図解は AI が生成したもので、人は確認していません。画面には「公開図解」「AI生成・未確認」と注意書きを出します。
公式の正答と食い違うメモや、目録と中身の合わない画像は使いません。「作り直す」を押すと自分で作ります。
公開先は環境変数 `PASSPATH_SHARED_INFOGRAPHICS_URL` で指定します（未設定なら探しません。既定では使いません）。

作者の公開先は ezonova です（2026-12-13 から配布。IPA の公開問題の図解 1,074問・1,085枚、ライセンス CC BY-NC 4.0）。

| 用途 | URL |
|---|---|
| passpath に設定する値（ベース URL。末尾に `/index.json` を付けない） | `https://web.ezonova.workers.dev/passpath/infographics` |
| 目録 | `https://web.ezonova.workers.dev/passpath/infographics/index.json` |
| 人が見る公開図解のページ | `https://web.ezonova.workers.dev/study/infographics/` |

自分の passpath で使うには:

1. `.env`（または起動環境の環境変数）に次の1行を足して、passpath を再起動します。
   ```
   PASSPATH_SHARED_INFOGRAPHICS_URL=https://web.ezonova.workers.dev/passpath/infographics
   ```
2. 問題を解くと、手元に図解が無い問題では公開図解が出ます（取り込んだものは `var/ai_images` と DB に保存し、次からは公開先に問い合わせません）。
3. オフラインで使う・解く前に揃えておくときは、まとめて取り込みます（全部で約2GB。途中で止めても、もう一度実行すれば残りから続きます）。
   ```powershell
   .venv\Scripts\python.exe -m tools.import_shared_infographics --dry-run          # 枚数と容量を数えるだけ
   .venv\Scripts\python.exe -m tools.import_shared_infographics --course ipa-sc   # 資格ごと（省略すると全部）
   ```
   取り込み方は画面と同じです（sha256 と正答の検証を通ったものだけ、自分の図解がある問題・削除した公開図解は取り込まない）。
   取り下げ・差し替えもこのときに手元へ反映します。取り込んだ図解は「今日の学習」の「図解生成済み」にも数えます。
4. やめるときは設定を消して再起動します。取り込み済みの図解はそのまま残ります（不要なら図解の「削除」）。

- 公開先へは passpath のサーバーから取りに行きます（ブラウザからではない）。目録は6時間ごとに取り直し、届かないときは10分は試しません。
- 公開先が止まっても学習は続けられます（取り込み済みは出る。無い問題は「図解」ボタンで自分で作れる）。
- 取り下げ・差し替えられた図解は、次に目録を取り直したときに手元の保存と会話から消えます。
- 「削除」した公開図解は取り込み直しません。「図解」ボタンを押すと自分で作ります。

自分で作った図解を公開するときは、書き出してから公開先へ置きます（DBは読み取り専用）。

```powershell
.venv\Scripts\python.exe -m tools.export_shared_infographics --db var\study.db --images var\ai_images --out <書き出し先> --withdrawn <取り下げ一覧>
```

取り下げ一覧は1行に「問題ID」または「問題ID 種類」（`infographic` / `infographic_elementary`）。書き出し直すと目録と画像から消えます。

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
.venv\Scripts\python.exe -m tools.ingest.setsumon   # 午後Ⅰ・Ⅱ: 回答欄に並べる「設問」の切り抜き範囲（pm の後に実行）
.venv\Scripts\python.exe -m tools.ingest.setsumon --sheet <outdir>  # 設問の切り抜きの目視確認シート
.venv\Scripts\python.exe -m tools.ingest.setsumon --record-review   # 目視確認後に設問の範囲ハッシュを記録
.venv\Scripts\python.exe -m tools.ingest.sheet <exam> <outdir>     # 切り抜きの目視確認シート
.venv\Scripts\python.exe -m tools.ingest.mcq --record-review [exam] # 目視確認後に範囲ハッシュを記録
.venv\Scripts\python.exe -m tools.ingest.retext     # 問題文テキストを LLM で読み直す（mcq/pm の後に実行。既定はローカル qwen3.5:9b、--engine luna --workers 10 で Codex を並列に）
.venv\Scripts\python.exe -m tools.ingest.classify   # 分野（中分類）の推定（Codex gpt-6-luna low、ChatGPTの利用枠を使う）
.venv\Scripts\python.exe -m tools.ingest.pm --comments [exam]  # 採点講評だけをテキスト層から取り直す（OCR不要）
.venv\Scripts\python.exe -m tools.ingest.pm --limits          # 論述の設問別字数だけを pm2_limits.yaml から入れ直す（OCR不要）
```

取込みは Windows 内蔵OCR（日本語）を使うため Windows 専用。稼働（表示）には不要。
問の境目・切り抜き範囲は Windows OCR の行の位置で決める。保存する問題文テキストだけを `retext` でローカルLLMの読みに
置き換える（`mcq`/`pm` をやり直すと Windows OCR に戻るので、`retext` を再実行する。読みは `var/llm-ocr/` にキャッシュ）。

SC（支援士）・高度7区分・AP も同じ手順で取り込む（`fetch` が H28 以降の各区分の PDF も集める。区分名は
`sa_am2` `sa_pm1` `sa_pm2` … `db_pm2`、`ap_am` `ap_pm`）。午後のツールは区分名を引数に
取ると、その区分だけを処理する。午後を取り込み直すと設問の切り抜き範囲が消えるため、他の資格の回を巻き込まないように指定する。

```powershell
.venv\Scripts\python.exe -m tools.ingest.mcq 2025r07a 2025r07h ...          # 四択（sc_am2 を含む回）
.venv\Scripts\python.exe -m tools.ingest.pm sc_pm sc_pm1 sc_pm2               # SC の午後だけ
.venv\Scripts\python.exe -m tools.ingest.pm_sheet var\pm-sheets ipa-sc-pm ipa-sc-pm1 ipa-sc-pm2
.venv\Scripts\python.exe -m tools.ingest.pm --record-review sc_pm sc_pm1 sc_pm2
.venv\Scripts\python.exe -m tools.ingest.setsumon sc_pm sc_pm1 sc_pm2
.venv\Scripts\python.exe -m tools.ingest.setsumon --sheet var\setsumon-sheets sc_pm sc_pm1 sc_pm2
.venv\Scripts\python.exe -m tools.ingest.setsumon --record-review sc_pm sc_pm1 sc_pm2
```

`mcq --record-review` は記録したハッシュをそのままプールへ反映する（OCRをやり直さない）。
検証の考え方と結果は `CONTEXT.md`、構成は `DESIGN.md`。

### 翔泳社の読者特典（B-1・B-2）

手元にある2026～2027年版の読者特典PDFを、対応する過去問から開けます。
一覧の「📘 翔泳社解説あり」が目印です。B-1は答案を提出した後、B-2は各作業段階で
「翔泳社の解答・解説を見る」を開くと読めます。ページ選択・前後移動と、原本PDFを開く操作に対応します。
出版社の解答・解説として表示し、IPA公式の解答例・AIの講評と区別します。

B-2は「模範解答」画面（ダッシュボードのB-2カード、または論述一覧の「模範解答を開く」）で、
20問の論文例（原稿用紙の「完成論文サンプル」ページ）を設問ア・イ・ウ（原本）と、IPA公式の出題趣旨・
採点講評（この問／全問共通）と並べて1問ずつ通読できます。
`←` `→` で前後の問、「全ページ」で設計書・解説・採点講評も表示。読了の印と最後に見た問は端末ごとに保存します。
論文例のページは原稿用紙の行番号の目盛りから判定し、索引は変更しません。

```powershell
.venv\Scripts\python.exe -m tools.ingest.reader_materials '<読者特典PDFを置いたフォルダ>'
# var/reader-review/mapping-*.png をすべて目視し、年度・午後Ⅰ/Ⅱ・問番号を照合してから有効化
.venv\Scripts\python.exe -m tools.ingest.reader_materials --record-review var/reader-review/candidate.json
```

PDFと索引はgit管理外の `var/reader_materials/` に保存します（`STUDY_READER_MATERIALS` で変更可）。
原本は書き換えず、SHA-256を照合します。確認済みの索引・原本がない資料は画面に出しません。
追加・変更後はサーバーを起動し直すと読み込みます。取り込み済み資料と異なるPDFの上書きは拒否します。
稼働環境で利用するには、コードの配布とは別に、確認済みの保管フォルダを稼働環境へ配置する必要があります。
教材PDF・索引・確認シートをGitや外部サービスへ送る手順はありません。

### AWS SAA-C03 の生成問題

```powershell
.venv\Scripts\python.exe -m tools.generate.saa generate --batch 2026g01 --count 10   # Codex で生成し、根拠ページと照合（ChatGPTの利用枠）
.venv\Scripts\python.exe -m tools.generate.saa sheet --batch 2026g01                 # 確認シート var/gen/2026g01/sheet.html（点検するAIが読む）
.venv\Scripts\python.exe -m tools.generate.saa record-review --batch 2026g01 --accept c01,c03 --reviewer claude-opus-5-5  # 点検で通した候補だけを教材へ
.venv\Scripts\python.exe -m tools.generate.saa reported --db var\study.db         # 学習者が「おかしい」と通報した問題
```

候補・照合の記録・取得したページ本文は `var/gen/`（git管理外）に置きます。教材へ書くのは `record-review` だけです。
解いていて違和感がある問題は、回答後の「この問題はおかしい」を押してください。理由が分からなくても構いません。
その問題は出題から外れ、点検をやり直すまで出ません。

## 資格の追加

`DESIGN.md` の「資格を追加する」を参照。コース定義（`content/courses/*.yaml`）と問題プール
（`content/pools/<pool>/`）を足せば、トップ・ダッシュボード・今日の学習・演習・分析はそのまま使える。

## 環境変数

| 変数 | 既定 | 説明 |
|---|---|---|
| `BASIC_AUTH_USER` / `BASIC_AUTH_PASSWORD` | admin / なし | 未設定なら `/healthz` 以外は 401（fail-closed） |
| `STUDY_HOST` / `STUDY_PORT` | 0.0.0.0 / 8018 | 待受 |
| `STUDY_DB` | `var/study.db` | 学習記録（SQLite） |
| `STUDY_READER_MATERIALS` | `var/reader_materials` | 個人用の読者特典PDF・確認済み索引 |
| `LOCAL_LLM_DISPATCHER_URL` | `http://127.0.0.1:11435` | ローカルLLM dispatcher |
| `STUDY_LOCAL_MODEL` | `qwen3.5:9b` | ローカルLLMのモデル（画像入力対応のもの） |
| `STUDY_LOCAL_MAX_TOKENS` | 3072 | ローカルLLMの出力の上限。まれな繰り返しの暴走で共通の dispatcher をふさがないため |
| `STUDY_CLASSIFY_MODEL` / `STUDY_CLASSIFY_EFFORT` | gpt-6-luna / low | 取込みの分野推定（`tools.ingest.classify`）に使う Codex のモデルと推論の深さ |
| `STUDY_RETEXT_MODEL` | qwen3.5:9b | 問題文テキストの読み直し（`tools.ingest.retext`）に使うローカルLLM（画像入力対応のもの） |
| `STUDY_RETEXT_CODEX_MODEL` / `STUDY_RETEXT_CODEX_EFFORT` | gpt-6-luna / low | 同じ読み直しを `--engine luna` で行うときの Codex のモデルと推論の深さ |
| `STUDY_CODEX_TIMEOUT` | 420 | Codex CLI の応答待ち（秒） |
| `STUDY_CODEX_IMAGE_TIMEOUT` | 1200 | Codex の画像生成（図解）の待ち時間（秒）。1枚 2〜10 分かかる |
| `STUDY_AI_IMAGES` | `var/ai_images` | 図解の画像の置き場所（git 管理外） |
| `PASSPATH_SHARED_INFOGRAPHICS_URL` | なし | 公開図解の公開先（`index.json` と `images/` を置いた URL）。未設定なら探さない |
| `STUDY_CODEX_MODEL` | gpt-6-luna | Codex のモデルの既定（`-m` で `~/.codex/config.toml` の既定を上書き）。画面で別のモデルを選べる |
| `STUDY_CODEX_EFFORT` | medium | Codex の `model_reasoning_effort` の既定（`-c` で上書き）。画面で変えられる |

## 出典・権利表記

このリポジトリは個人が学習のために作った非公式のツールで、IPA・AWS・翔泳社・OpenAI のいずれとも関係がなく、
これらの団体が提供・承認・推奨するものではない。

### IPA の過去問題

- `content/pools/ipa-*` の問題・解答例・出題趣旨・採点講評の著作権は IPA（独立行政法人情報処理推進機構）にある。
  IPA は、教育目的など試験制度の意義に反しない限り、出典の明記を条件に許諾・使用料なしでの利用を認めている
  （[IPA「試験に関するよくある質問」](https://www.ipa.go.jp/shiken/faq.html) の「過去問題の使用方法」）。
  本リポジトリは、この範囲の教育目的の使用として過去問題を収録している。
- 画面の各問題に「出典：令和7年度 春期 ITストラテジスト試験 午前Ⅱ 問12」の形で表示する。
  平成28年度の情報処理安全確保支援士試験の区分は、前身の情報セキュリティスペシャリスト試験の名前で表示する。
- **改変について**: 収録している問題文等のテキスト（`ocr_text`・`intent`・`comment`・解答例の文字列など）は、
  IPA が公表する PDF を機械で読み取った（OCR・ローカルLLM・Codex）もので、読み取りの誤り・表組みの崩れ・
  図表の欠落を含むことがある。正は IPA の原本 PDF で、画面では原本の該当範囲を画像で表示している。
  内容の書き換え（要約・言い換え）はしていない。原本 PDF 自体は収録していない（`tools.ingest.fetch` で IPA から取得する）。
- 分野の分類・AI 解説・講評・図解は AI の出力で、IPA の公式情報ではない。

### AWS 認定（SAA-C03）

- 「AWS」「Amazon Web Services」「AWS Certified Solutions Architect - Associate」は Amazon.com, Inc. またはその関連会社の商標。
  本ツールは非公式の学習ツールで、AWS とは関係がない。
- `content/pools/aws-saa-gen` の問題は、試験ガイドの分野とAWS公式ドキュメントをもとに AI が作った練習問題で、
  実際の試験問題ではなく、試験問題を再現したものでもない。各問の根拠として AWS 公式ドキュメントの URL を付けている。

### 出版社の読者特典

- 翔泳社の書籍の読者特典 PDF を手元で読む機能があるが、PDF・索引・本文は収録していない（`var/` に置き、git 管理外）。
  書籍を購入した本人が、自分の手元の特典を読むための機能。

### AI の出力

- AI 解説・図解の画像（OpenAI の画像生成）は、利用者ごとの `var/` に保存し、収録していない。
  画面では「AI生成」と表示し、公式情報と区別している。
- 公開図解は、利用者が作った図解を、人が確認しないまま「AI生成・未確認」として公開するもの。リポジトリには収録せず、
  公開先（`PASSPATH_SHARED_INFOGRAPHICS_URL`）から配る。出典（IPA の年度・期・区分・問番号）を目録に持つ。

### ライセンス

自作のコードと文書は ezonova Personal Use License 1.0（`LICENSE`）。個人の学習・趣味など業務以外の目的に限り無料で使え、業務での利用、再配布、改変版の公開、他の製品・サービスへの組み込み、販売には事前の許可が必要。`content/pools/ipa-*` の IPA の過去問題、同梱ライブラリ、各社の商標はその対象外で、それぞれの権利者に帰属する。この変更より前に MIT License で公開した版には、その MIT License が引き続き適用される。

### 同梱ライブラリ

- `web/vendor/mermaid.min.js`（MIT License）。ライセンス本文は `web/vendor/LICENSE-mermaid.txt`。

## Androidへの追加（PWA）

HTTPSで配信したURLをAndroidのChromeで開き、必要な認証を済ませてからメニューの「アプリをインストール」または「ホーム画面に追加」を使います。インストール対応のマニフェストと192/512pxのPNGアイコンを同梱しています。Tailscale経由でもHTTPSのURLが必要で、HTTPのIPアドレス直結とは別にHTTPS配信を設定します。

オンライン利用専用です。Service Workerやオフラインキャッシュは追加せず、PCのサーバーとネットワーク（VPN経由ではTailscale）の接続が必要です。HTTPS配信の設定・稼働環境への反映・Android実機でのインストール、単独ウィンドウ起動、再起動後の認証確認は未実施です。
