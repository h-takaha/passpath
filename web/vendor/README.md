# 同梱ライブラリ

| ファイル | 版 | 取得元 | sha256 | ライセンス |
|---|---|---|---|---|
| mermaid.min.js | mermaid 12.1.0 | https://cdn.jsdelivr.net/npm/mermaid@12.1.0/dist/mermaid.min.js | 6484afc32872a3aa16cac9a76ba1816a1ed4cc870a6593cc2e17757750f518b2 | MIT（本文は `LICENSE-mermaid.txt`。npm の mermaid@12.1.0 に同梱のもの） |

AI解説の図（flowchart）を描くために使う。約5MBあるため、図を含む解説を初めて表示したときだけ読み込む（`web/js/core.js` の `loadMermaid`）。
Tailscale 経由・外部回線なしでも動くよう、CDN からではなくここから配信する。
