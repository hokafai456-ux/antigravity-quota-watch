"""將 alerts.json 轉成 GitHub Issue 內容（標題同內文），俾 workflow 用 gh 開 Issue。"""
import json
import os
import sys
from pathlib import Path

alerts = json.loads(Path("alerts.json").read_text("utf-8")) if Path("alerts.json").exists() else []
if os.environ.get("TEST_ALERT") == "true":
    alerts = [{
        "group": "測試", "source": "test", "url": "https://github.com/hokafai456-ux/antigravity-quota-watch",
        "first_seen": "（測試）", "announced": None, "mentioned_times": [],
        "text": "呢封係測試 email，確認派額度通知送得到。唔使理。", "looks_like_reset": True,
    }]
if not alerts:
    sys.exit(0)

groups = sorted({a["group"] for a in alerts})
title = f"🧧 {' / '.join(groups)} 疑似派額度 / reset 公告（{len(alerts)} 條）"
lines = ["@hokafai456-ux 監察偵測到新的額度公告：", ""]
for a in alerts:
    lines += [
        f"### [{a['group']}] {a['source']}",
        f"- **原文**：{a['text']}",
        f"- **公告 / 版本日期**：{a['announced'] or '頁面冇寫'}",
        f"- **內文提到的 reset 日期時間**：{', '.join(a['mentioned_times']) or '公告冇寫明實際時間'}",
        f"- **偵測時間（香港時間）**：{a['first_seen']}",
        f"- **來源**：{a['url']}",
        "",
    ]
lines += ["---", "提示：個人帳戶實際 reset 時間要喺 Antigravity「模型名稱 → View Usage」或 Claude「Settings → Usage」確認。"]
Path("issue_title.txt").write_text(title, "utf-8")
Path("issue_body.md").write_text("\n".join(lines), "utf-8")
print(title)
