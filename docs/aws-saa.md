# AWS Certified Solutions Architect – Associate（SAA-C03）コース設計

状態（2026-11-14）: コース定義・分野体系・`mcqx` 形式（採点・画面・今日の学習・模試・AI解説）は実装済み。
生成ツール `tools/generate/saa.py` も実装済み。手書きの見本3問（`2026g00`、未確認なので出題しない）は残してある。生成問題の扱いの共通ルールは `DESIGN.md`「生成プール」。

## 前提（公式に確認したこと）

出典: AWS「AWS Certified Solutions Architect - Associate (SAA-C03)」試験ガイド
（https://docs.aws.amazon.com/aws-certification/latest/solutions-architect-associate-03/solutions-architect-associate-03.html 、
日本語版は `/ja_jp/` 配下。2026-11-14 確認）。

- 採点対象50問＋採点対象外15問（区別されない）。スケールスコア100〜1,000で720以上が合格。補償型（分野ごとの足切りなし）。
- 形式: 単一選択（正解1・誤答3）と複数選択（5つ以上の選択肢から正解2つ以上）。無回答は不正解、誤答の減点なし。
- 分野と配点: 1 セキュア 30% / 2 弾力性 26% / 3 高性能 24% / 4 コスト最適化 20%。タスクは計14（下の分野体系）。
- 出題範囲のサービス一覧（16カテゴリ・約118サービス、「網羅的でなく変わり得る」と明記）と範囲外の一覧がある。
- 試験ガイドの更新は、試験への反映の約1か月前に公開される（Revisions ページ）。

- 試験時間は130分（AWS 試験概要ページ https://aws.amazon.com/certification/certified-solutions-architect-associate/ 。試験ガイドには記載が無い）。

確認できていないこと:
- Revisions ページの版と日付（読み取りでは v1.0 / v1.1 が 2026年の日付だったが、試験開始の2022年と合わず、未検証）。
- 日本語版のタスク名の訳（英語版で確認した）。

使わないもの: 本番の問題（受験規約で機密。いわゆるダンプは閲覧も違反）、Skill Builder の公式練習問題の転載、
出どころの分からない問題サイト。

## 構成（既存の層にどう載せるか）

| 層 | AWS版 | 既存から変えたもの |
|---|---|---|
| コース定義 | `content/courses/aws-saa.yaml`。科目1つ（module `mcq`）、65問・130分。`pass` は note だけ（基準点なし） | `plan.require_infographic`（既定 true）、`order`（トップの並び）、`past_questions_label` を追加 |
| 分野体系 | `content/taxonomies/aws-saa-c03.yaml`。groups=4分野（`weight`=配点%）、fields=14タスク | 無し（形式は `ipa-ccsf.yaml` と同じ） |
| 問題プール | `content/pools/aws-saa-gen/`。`provenance: ai_generated`、`format: mcqx` | カタログが生成問題の必須項目を検査し、分野を問題の `task` から付ける（`field_provenance: generated`） |
| 学習モジュール | 既存の `mcq` に形式 `mcqx` を追加（選択肢数可変・正解集合） | 別モジュールにすると `module == "mcq"` の分岐（10か所以上）を二重化するため、形式で分ける。`mcq4` の経路は不変 |
| 共通エンジン | SRS・弱点分析はそのまま。今日の学習は図解必須を外し、記述・論述の無いコースは常に択一中心 | `planner.has_b` |
| 取込みツール | `tools/generate/`（候補生成・根拠照合・確認シート・`--record-review`） | **未実装** |

### 分野体系（`aws-saa-c03.yaml` の中身）

- 1 セキュア（30%）: 1.1 AWSリソースへのセキュアなアクセス / 1.2 セキュアなワークロードとアプリケーション / 1.3 データセキュリティ管理
- 2 弾力性（26%）: 2.1 スケーラブルで疎結合 / 2.2 高可用性・耐障害性
- 3 高性能（24%）: 3.1 ストレージ / 3.2 コンピューティング / 3.3 データベース / 3.4 ネットワーク / 3.5 データ取込み・変換
- 4 コスト最適化（20%）: 4.1 ストレージ / 4.2 コンピューティング / 4.3 データベース / 4.4 ネットワーク

分野の配点を体系に持たせ、模試の出題配分と弱点分析の重み付けに使う。

## 問題の形（`mcqx`）

見本は `content/pools/aws-saa-gen/2026g00.json`。ファイルには `provenance: ai_generated` と `taxonomy` を書く。

```json
{
  "id": "gen:aws-saa:2026g01:q01",
  "format": "mcqx",
  "task": "1.2",
  "stem": "問題文（日本語）",
  "choices": [{"key": "A", "text": "..."}, "...（4〜6個）"],
  "answer": ["B", "D"],
  "select": 2,
  "rationale": [{"key": "A", "correct": false, "claim": "選択肢の主張", "reason": "正誤の理由"}, "..."],
  "sources": [{"url": "https://docs.aws.amazon.com/...", "note": "根拠の該当箇所の要約"}],
  "generated": {"provider": "codex", "model": "...", "at": "2026-11-14T..."},
  "review": {"sha256": "...", "at": "...", "checks": ["grounding", "visual"]},
  "verified": true
}
```

- 複数選択は `select`（選ぶ数）を問題文にも明示する。採点は「正解集合と完全一致」だけを正解とする（本番に部分点は無い）。
- 回答は正規化した文字列（並べ替えて `"A,C"`）で `attempts.choice` に保存する。DBの形は変えない。
- 画面: 数字キー `1`〜`6` で選択（複数選択は切替、`Enter` で回答）。`a`〜`d` は自信度の `C` と衝突するので使わない。
- 図解は対象外（図解のメモの検証が四肢択一・単一正答を前提にしているため）。AI解説は画像なしで本文と根拠URLを渡す。
- 模試は基準点を出さず、正答率だけを示す。確認済みの問題が問数に満たないときは、ある分だけで時間も比例して短くする。
- `rationale` は主張と理由を分ける（図解のメモで、誤った選択肢の主張と正しい事実が混ざった失敗の再発防止）。
- 根拠は AWS公式ドキュメント（docs.aws.amazon.com、aws.amazon.com のFAQ・ホワイトペーパー）に限る。

## 生成と確認の流れ

```powershell
.venv\Scripts\python.exe -m tools.generate.saa generate --batch 2026g01 --count 10   # 生成と照合（中断しても同じ引数で続きから）
.venv\Scripts\python.exe -m tools.generate.saa status --batch 2026g01
.venv\Scripts\python.exe -m tools.generate.saa sheet --batch 2026g01                 # var/gen/2026g01/sheet.html
.venv\Scripts\python.exe -m tools.generate.saa record-review --batch 2026g01 --accept c01,c03
.venv\Scripts\python.exe -m tools.generate.saa blueprint                            # 設計表の埋まり具合と重複
```

0. **設計表**（`tools/generate/saa_blueprint.json`）: 目標は195問（本番3回分）。論点を先に195個決めてあり、
   問題どうしの重複を防ぐ。分野の配点どおりに 58/51/47/39 問（30/26/24/20%）、タスクごとの内訳は
   1.1:20, 1.2:20, 1.3:18, 2.1:26, 2.2:25, 3.1〜3.3:各10, 3.4:9, 3.5:8, 4.1:10, 4.2:10, 4.3:9, 4.4:10。
   各論点は「どの条件なら、どれを選ぶか」の決め手（`point`）と、元になった試験ガイドの項目（`guide`、英語の逐語。ツールが本文と照合）を持つ。
   Codex が試験ガイドの4分野のページから下書きし、タスクをまたいで決め手が同じ論点（例: SNS→SQS のファンアウトが2.1と3.2の両方、
   CloudFront が3か所）を Claude が差し替えた（2026-11-15、47個）。それまでに記録した26問は25個の論点に対応付けた。
   2026g01 q02 と 2026g04 q05 はどちらも SNS→SQS のファンアウトで、既出の論点を渡すだけでは重複を防げなかった例（両方とも残してある）。
1. **出題計画**（`plan_blueprint`）: 設計表のうち問題の無い論点から、埋まった割合の最も低いタスクを順に選ぶ。計画は最初の実行で
   `var/gen/<batch>/candidates.json` に保存し、再実行は同じ論点の続きから作る。設計表が無いときは `plan_tasks`（配点に比例してタスクを回す）。
   選ぶ数は論点ごとに決めてある（設計表では約2割が複数選択）。
2. **生成**: Codex（ChatGPT経路、既定の深さ high）で1問ずつ。タスク名・内容、設計表の論点と決め手、プールで既に出た論点を渡す。
   形の検査（選択肢数・正答と選ぶ数・選択肢ごとの判断と正答の一致・根拠URLがAWS公式か）に落ちた候補は除く。
3. **根拠の照合**: ツール自身が根拠ページを取得し（`tools/generate/pages.py`。docs.aws.amazon.com / aws.amazon.com の https だけ、
   本文を `var/gen/pages/` に sha256 付きで保存）、本文を渡して生成とは別の呼出しで判定させる。通す条件は、
   判定が supported・正答が本文で裏付けられる・正答が一つに決まる・全選択肢の判断が本文と合う・**本文からの逐語の引用が
   ツールの照合で本文に実在する**こと。最後の条件はAIの判定に頼らず文字列で確かめる（もっともらしい引用の捏造を落とす）。
   落ちた候補は、検証者の指摘（判定・選択肢ごとの指摘）を作問者に返して作り直させ、もう一度照合する（既定1回、`--revisions`）。
   照合の基準は緩めない。作り直す前の候補は `history` に残す。作成済みで通っていない候補は `--redo` で作り直せる。
   初回の試行（2026-11-14、3問）では3問とも落ちた。2問は本当に正答が一つに決まらない問題だった
   （例: 容量を増やさずに IOPS を満たす問題で、コストの条件が無く io2 も正解になる）。残り1問は誤答の判断を根拠ページで確かめられなかった。
4. **点検**: 生成・照合をした Codex とは別のAI（Claude）が確認シート（HTML）を読み、問題として成り立つか・日本語とサービス名・
   引用が正答を支えているかを見る。学習者は正誤を判断できないので、人の目視確認は求めない（2026-11-14 利用者の判断）。
   照合は「根拠ページと食い違わないか」しか見ないため、問題文の要件のうち根拠ページが触れていない部分は素通りする。
   点検では、問題文の要件を1つずつ正答が満たすかを確かめる。例（2026g02 c05、記録せず）: 「SQLインジェクションや
   クロスサイトスクリプティングを遮断」に対し正答が AWS WAF の Common Rule Set だった。SQLインジェクションは別の
   ルールグループ（SQLi rule set）の担当で、根拠ページが SQLi に触れていなかったため照合を通っていた。
5. **記録**: `record-review --accept c01,c02 --reviewer claude-opus-5-5` で、名指しした照合済みの候補だけを
   `content/pools/aws-saa-gen/<batch>.json` へ書く。設計表の論点の `items` に問題の id を足す。点検で採らなかった候補の論点は空いたままで、後のバッチで作り直す。点検者を `review.reviewer` に残す。
   確認ハッシュ（`app/content/generated.py` の `review_hash`）は、学習者に見せる中身（タスク・問題文・選択肢・正答・
   選ぶ数・判断・根拠）から作る。記録後に中身が変わるとカタログが未確認として扱い、出題しない。
6. **運用中の通報**: 解いた後の「この問題はおかしい」で、その確認ハッシュの問題を出題から外す。
   `python -m tools.generate.saa reported --db <DB>` で通報された問題を一覧し（DBは読み取り専用）、点検・作り直しをする。

費用: 1問あたり Codex を2回呼ぶ（ChatGPTの利用枠）。初回は少数で品質を確かめてから増やす。

## 残り

1. 模試の出題配分を分野の配点（`weight`）どおりにする。
