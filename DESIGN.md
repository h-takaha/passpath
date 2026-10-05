# Study — 設計

## 全体

```
ブラウザ（PC / スマホ, Tailscale）
  └ web/  … build不要の ES modules SPA（core / app(router) / views / ai / ext）
FastAPI（app/）
  ├ api/common.py    トップ・ダッシュボード・今日の学習・演習条件・画像・履歴・教材検証
  ├ modules/         学習モジュール（資格に依存しない）: mcq / written / essay
  ├ extensions/      コース拡張（資格固有の機能）: st_experience
  ├ engine/          study（記録・セッション）/ srs / planner / analytics
  ├ ai/              providers（local / codex）/ prompts / service（ジョブ）
  ├ content/         catalog（教材の読込み）/ render（原本PDFからの描画）
  └ db.py            SQLite（利用者の学習状態だけ）
content/（git管理, 教材の正本）
  ├ courses/*.yaml   コース定義（科目・形式・時間・問数・配点・合格基準・旧名・実施期間・拡張）
  ├ pools/<pool>/    問題プール（年度ごとのJSON + 分野の推定 fields.json）
  ├ taxonomies/      分野体系（IPA出題範囲の中分類）
  └ sources/         出典台帳 manifest.json と、目視確認・転記の記録 overrides/
var/（git管理外）    sources/（IPA原本PDF）, study.db, ログ
tools/ingest/        教材取込み（取得・OCR・切り分け・突合・確認シート・分類）
```

## 層の分け方（資格を増やしても既存を作り直さないため）

| 層 | 何を持つか | 資格追加時 |
|---|---|---|
| コース定義（データ） | 科目、各科目のモジュール種別とプール、時間・問数・配点・合格基準、実施期間、版、拡張 | yaml を1つ足す |
| 問題プール（データ） | 問題・正答・原本の範囲・出典。コースから独立し、複数コースで共有できる | 取込んで置く |
| 学習モジュール（コード） | mcq（四肢択一）、written（記述）、essay（論述）。画面・API・採点・復習 | 既存を使う。新しい形式（実技など）のときだけ追加 |
| コース拡張（コード） | 資格固有の機能（ST: 実務経験ストック）。名前空間付きのテーブルとAPI、画面 | 必要なときだけ追加 |
| 共通エンジン | SRS、今日の学習、弱点分析、学習時間、AI家庭教師 | 変更不要 |

- 高度共通の午前Ⅰは `ipa-koudo-am1` プールとして独立させてある。情報処理安全確保支援士など他の高度試験の
  科目A-1は、同じプールを参照するだけで使え、回答履歴もコースごとに持てる（item_state は course+item_id）。
- 2027年度から試験制度が変わる予定のため、コース定義は `edition` を持つ。新制度は新しい定義として足す。

### 資格を追加する

1. 問題を取り込む: `content/pools/<pool>/<exam>.json`（形式は既存のプールと同じ。`format` は mcq4 / written / essay）
   と出典台帳 `content/sources/manifest.json`。IPA以外の資格では取込みツールを別途用意する。
2. `content/courses/<id>.yaml` を書く（`ipa-st.yaml` が見本）。subjects の `module` と `pools` を指定する。
3. 資格固有の機能が要るなら `app/extensions/<ext>.py`（router と migration）と `web/js/ext/<ext>.js` を足し、
   `app/main.py` の `EXTENSIONS` と `web/js/app.js` の `EXTENSIONS` に登録、コース定義の `extensions` に書く。
4. `pytest`（教材の整合性）と `doctor.py` で確認する。

カタログは起動時に、コースが参照するプールの存在と、プールの形式とモジュールの対応を検査し、
食い違えば起動を止める。

## 教材の正確性

- **問題文は書き換えない**: IPAの問題冊子PDFは画像のみ（テキスト層なし）。問題は「原本PDFの該当範囲」を
  サーバーで描画して表示する（`content/render.py`）。表示の都合で行うのは、インクの無い余白の切り落としだけ。
- **範囲の決め方**: Windows内蔵OCRで「問N」見出しの位置を取り、番号と出現順が整合する列（DP）だけを採る。
  読めない見出しは前後の見出しの位置から補完し、issue に記録する。全問を確認シートで目視し、
  範囲のハッシュを `overrides/segmentation_review.yaml` に記録。範囲が変わるとハッシュが外れ、確認済みでなくなる。
- **正答**: 解答例PDFのテキスト層から問番号と正解を読み、件数・番号の一致を検査。テキスト層の無い1文書は
  目視転記し、OCRの読取りと照合した記録を `overrides/` に置く。
- **出典**: PDFごとに URL・sha256・取得日時を台帳に記録。画面には IPA の推奨表記で出典を表示し、原本PDFへリンク。
- **AIと公式の区別**: 公式情報には「IPA公式」、AIの出力には「AI生成」（provider・model・生成時刻つき）、
  分野分類には「推定」を付ける。AIの出力を教材ファイルへ書き戻す経路は持たない。
- **検証に通らない問題は出題しない**（`verified: false` は演習・今日の学習・模試の対象外）。

## 学習エンジン

- **SRS**（`engine/srs.py`）: 不正解→翌日、正解だが自信なし→2日後、自信あり→ 1,3,7,16,35,80日と伸ばす。
  7日以上空けて正解できた段階を「定着」とする。
- **今日の学習**（`engine/planner.py`）: 期限が来た復習 → 「後で解く」 → 苦手分野の未着手 → 新しい年度の未着手。
  試験の実施期間（コース定義）で重みを変え、A群の期間が終わるまでは四択、その後は記述・論述を中心にする。
  各問に選んだ理由を付ける。
- **弱点分析**（`engine/analytics.py`）: 分野別の正答率（最低3回）、直近14日とそれ以前の比較、誤答原因の自己申告、
  間違いの多い問題、模試の推移。合格確率のような推定値は出さない。
- **セッション**: 演習・今日の学習・模試は sessions に問題列と回答を持ち、1問ごとに保存する。
  模試は採点まで正誤を返さず、残り時間も保存して再開できる。

## AI家庭教師

- `ai/providers.py`: `local`（dispatcher `/api/chat`、画像入力つき）と `codex`（`codex exec` を read-only sandbox・
  空の一時ディレクトリ・`--ephemeral --ignore-rules` で1回呼ぶ。モデルは `-m`（`STUDY_CODEX_MODEL`、既定 gpt-6-luna）、
  推論の深さは `-c model_reasoning_effort`（`STUDY_CODEX_EFFORT`、既定 medium）で `~/.codex/config.toml` の既定を上書きする）。外部APIキーは使わない。
- `ai/prompts.py`: 全体の規則（公式優先・不確実は明示・OCRは誤りを含む）と、四択・記述・論述・経験提案の文脈。
  四択は原本の切り抜き画像をモデルに渡す。論述は代筆しないコーチとして振る舞わせる。
- `ai/service.py`: 応答はジョブとして実行し、画面はポーリングで待つ。経験提案は登録済みIDだけを残す（架空の経験を除外）。
- **解説の保存と再利用**（`ai_cache`）: 四択の定型の依頼（AI解説・図解・もっと簡単に など）は、学習者の回答や履歴を
  文脈に入れずに作り、問題ごとに保存する。「なぜ間違えた？」「なぜこの選択肢はダメ？」は選んだ選択肢ごとに保存する。
  初めて頼んだときだけAIを呼び、2回目以降は保存済みを即座に出す（画面に「保存済み」）。「作り直す」で今のAI経路で作り直し、
  保存し直す。自由入力の質問・記述・論述の講評は答案や会話に依るので保存しない。保存は `PROMPT_VERSION` ごとで、
  プロンプトを変えたら版を上げると古い保存は使われなくなる。事前の一括生成はしない（初めて解いたときに作る）。
- **図解（インフォグラフィック）**: 問題に合う図を2〜4個組み合わせた1枚。図の種類は15種（フロー・プロセス・関係・比較・
  マトリクス・階層・ツリー・タイムライン・循環・ベン・ピラミッド・概念・構造・配置・グラフ）。
  - AIには「どの図を使い、何を載せるか」だけを JSON で返させ（`ai/infographic.py` の SCHEMA）、描画は画面側が種類ごとに
    HTML/SVG で行う（`web/js/infographic.js`）。AIに描画の記法を書かせないので、記法の崩れで図が出ないことがない。
    関係図・分岐のあるフロー図は、配置計算のために JSON から mermaid の記法を組み立てて描く（`web/vendor/mermaid.min.js`）。
  - 返ってきた JSON は `infographic.normalize` で検証し、項目が足りない図・種類の重複を落として保存する。
  - **図解は Codex で作る**（画面の選択に関わらない）。ローカルLLMは形は守れても、図の選び方と中身（表の列数・グラフの値）が
    崩れたため（CONTEXT.md）。ChatGPT の利用枠を使うので、作るのは利用者が「図解（Codex）」を押したとき
    （または「間違えたら図解も作る」を有効にしたとき）だけ。保存済みの図解は毎回自動で出る。
  - 文章の解説は表で比較を書かせ、図は図解に任せる（以前は解説に mermaid のフロー図を1つ入れさせていたが、フロー図に偏った）。

## データ（SQLite）

attempts（回答・自信度・誤答原因）、item_state（SRS・お気に入り・後で解く）、sessions、activity（学習時間）、
settings（A-1免除など）、ai_messages、written_answers、essays / essay_versions、st_experiences（拡張）。
migration は `db.py` の番号順リストで一度だけ適用する。
