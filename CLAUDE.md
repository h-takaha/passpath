# study — Claude 開発方針（L3: この repo 固有）

1. まず `C:\lab\git\agent-ops\configs\shared\OPERATING_RULES.md` を Read（全体ルール）。
2. 次に本 repo の `README.md` / `DESIGN.md` / `CONTEXT.md` を Read（構造・教材の検証方法・ハマりどころ）。

## メモ

- 教材（`content/`）は正本。問題文・正答・切り抜き範囲を手で書き換えない。直すときは取込みツールで作り直し、
  確認シートで目視してから `--record-review` でハッシュを記録する。
- AIの出力を教材ファイルへ書き戻さない。公式／AI生成／推定の区別を画面とデータの両方で保つ。
- 開発の動作確認は別DB（`STUDY_DB=var\dev.db`）と port 8118。稼働は port 8018（予定: `C:\lab\run\study`）。
- `.env` と `var/`（原本PDF・DB）はコミットしない。
