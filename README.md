# antigravity-quota-watch

用 GitHub Actions 每 3 小時讀取 Antigravity、Claude、Codex 官方公開頁面，偵測同額度（quota / rate limit）有關的**新**公告。

- 監察來源：`antigravity.google/docs/changelog`、`antigravity.google/blog`、`blog.google/rss`（只計提到 Antigravity 的文章）
- 結果：[`status.json`](status.json)（俾 AI skill 讀）、[`STATUS.md`](STATUS.md)（俾人睇）
- 限制：只偵測公開公告，**讀唔到個人帳戶的 reset 倒數**。
- 手動執行：Actions → quota-watch → Run workflow

