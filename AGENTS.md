# study — Codex 常設ルール（L3: この repo 固有）

- 作業前に `C:\lab\git\agent-ops\configs\shared\OPERATING_RULES.md` と本 repo の `README.md` / `DESIGN.md` / `CONTEXT.md` を読む。
- 教材（`content/`）は正本。問題文・正答・切り抜き範囲を手で書き換えない（取込みツール → 目視確認 → `--record-review`）。
- AIの出力を自動で教材へ書き込まない。公式／出版社／AI生成／推定の区別を保つ。例外は生成プール
  （`provenance: ai_generated`）だけで、根拠の照合と、生成とは別のAIによる点検を経て `record-review` で記録した候補に限る。
  点検がAIであることを記録と画面に残す（`DESIGN.md`「生成プール」）。
- 開発確認は `STUDY_DB=var\dev.db`・port 8118。稼働は port 8018。`.env` と `var/` はコミットしない。
