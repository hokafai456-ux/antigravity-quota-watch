"""Antigravity / Claude / Codex 額度公告監察程式。

定時讀取 Antigravity、Anthropic（Claude）同 OpenAI（Codex）官方公開頁面，
找出「新出現」而且提到額度（quota / rate limit / usage limit 等）的句子，
結果寫入 status.json 同 STATUS.md；疑似「派額度 / reset」的新公告另外寫入 alerts.json，
由 GitHub Actions 開 Issue，GitHub 會自動 email 通知 repo 擁有人。

只用 Python 標準函式庫，唔需要安裝任何套件。
"""
import hashlib
import html
import json
import os
import re
import sys
import urllib.request
from datetime import datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent
STATE_FILE = ROOT / "state.json"      # 已見過的句子 hash（基線）
STATUS_FILE = ROOT / "status.json"    # 俾 skill 讀的精簡結果
STATUS_MD = ROOT / "STATUS.md"        # 俾人睇的版本
ALERTS_FILE = ROOT / "alerts.json"    # 今次新出現的疑似 reset 公告（唔入 git，俾 workflow 開 Issue）

HKT = timezone(timedelta(hours=8))
MAX_HITS = 40
HEARTBEAT_HOURS = 3  # 冇新嘢時，最多隔幾耐更新一次 checked_at（避免每 15 分鐘 commit 一次）

SOURCES = [
    # ---- Antigravity ----
    {"id": "antigravity-changelog", "group": "Antigravity", "url": "https://antigravity.google/docs/changelog", "type": "html"},
    {"id": "antigravity-blog", "group": "Antigravity", "url": "https://antigravity.google/blog", "type": "html"},
    {"id": "google-blog-rss", "group": "Antigravity", "url": "https://blog.google/rss/", "type": "rss",
     "must_contain": r"(?i)antigravity"},
    # ---- Claude（Anthropic 官方）----
    {"id": "claude-app-release-notes", "group": "Claude", "url": "https://support.claude.com/en/articles/12138966-release-notes", "type": "html"},
    {"id": "claude-platform-release-notes", "group": "Claude", "url": "https://docs.claude.com/en/release-notes/overview", "type": "html"},
    {"id": "anthropic-news", "group": "Claude", "url": "https://www.anthropic.com/news", "type": "html"},
    {"id": "claude-blog", "group": "Claude", "url": "https://claude.com/blog", "type": "html"},
    {"id": "claude-code-changelog", "group": "Claude", "url": "https://raw.githubusercontent.com/anthropics/claude-code/main/CHANGELOG.md", "type": "markdown"},
    # ---- Codex（OpenAI 官方）----
    {"id": "codex-changelog", "group": "Codex", "url": "https://developers.openai.com/codex/changelog", "type": "html"},
    {"id": "chatgpt-release-notes", "group": "Codex", "url": "https://help.openai.com/en/articles/6825453-chatgpt-release-notes", "type": "html"},
    {"id": "openai-community-announcements", "group": "Codex", "url": "https://community.openai.com/c/announcements/6.rss", "type": "rss"},
    {"id": "openai-news-rss", "group": "Codex", "url": "https://openai.com/news/rss.xml", "type": "rss",
     "must_contain": r"(?i)codex|rate limit|usage limit"},
]
GROUPS = ("Antigravity", "Claude", "Codex")

# 同額度有關的關鍵字（記錄用）
KEYWORDS = re.compile(
    r"(?i)\bquotas?\b|\brate[- ]limits?\b|\busage limits?\b|\busage caps?\b|\bweekly limits?\b|"
    r"\b(?:reset|refresh(?:ed)?)\b[^.]{0,40}\b(?:limits?|quotas?|usage|credits)\b|"
    r"\bAI credits\b|額度|配額"
)
# 疑似「派額度」：reset/提升動詞 同 額度名詞 喺 60 字內一齊出現
_VERB = r"(?:reset(?:ting)?|refresh(?:ed)?|restor(?:e|ed|ing)|replenish(?:ed)?|bonus|doubl(?:e|ed|ing)|increas(?:e|ed|ing)|higher|raised?|boost(?:ed)?|extra)"
_NOUN = r"(?:limits?|quotas?|usage|credits|allowance)"
RESET_LIKE = re.compile(rf"(?i)\b{_VERB}\b.{{0,60}}\b{_NOUN}\b|\b{_NOUN}\b.{{0,60}}\b{_VERB}\b")
# 修 bug 句子通常唔係派額度，避免誤報
NOT_RESET = re.compile(
    r"(?i)^\s*[-*]?\s*(?:fixed|fix|fixes|resolved)\b|\berror\b|\bbug\b|\bdisplay(?:ed|s)?\b|"
    r"`|\bpanels?\b|\bbanners?\b|\bshow(?:s|ing)?\b|\bplugins?\b|\bAPI keys?\b|\bSDK\b|\bscrollbars?\b|\btime zone\b|"
    r"^\s*[-*]?\s*(?:\[[^\]]+\]\s*)?(?:added|adjusted|improved|updated)\b(?!.*\b(?:subscribers?|users|customers|plans?)\b)"
)

MONTHS = r"(?:Jan(?:uary)?|Feb(?:ruary)?|Mar(?:ch)?|Apr(?:il)?|May|June?|July?|Aug(?:ust)?|Sep(?:t(?:ember)?)?|Oct(?:ober)?|Nov(?:ember)?|Dec(?:ember)?)"
DATE_RE = re.compile(rf"\b{MONTHS}\.? \d{{1,2}},? \d{{4}}\b|\b\d{{4}}-\d{{2}}-\d{{2}}\b|\b\d{{1,2}} {MONTHS} \d{{4}}\b")
TIME_RE = re.compile(r"(?i)\b\d{1,2}(?::\d{2})?\s?(?:am|pm)\b(?:\s?(?:PT|PST|PDT|ET|EST|EDT|UTC|GMT))?|\b\d{1,2}:\d{2}\s?(?:UTC|GMT|PT|ET)\b"
                     r"|\b(?:today|tomorrow|tonight|this week|next week|immediately)\b")


def fetch(url: str) -> str:
    req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/130 Safari/537.36 antigravity-quota-watch"})
    with urllib.request.urlopen(req, timeout=40) as r:
        return r.read().decode("utf-8", "ignore")


def html_to_text(raw: str) -> str:
    raw = re.sub(r"(?is)<(script|style|noscript|svg)[^>]*>.*?</\1>", " ", raw)
    raw = re.sub(r"(?i)<br\s*/?>|</(p|li|h[1-6]|div|tr)>", ". ", raw)
    text = html.unescape(re.sub(r"<[^>]+>", " ", raw))
    return " ".join(text.split())


def rss_items(raw: str, must_contain: str | None) -> list[tuple[str, str | None]]:
    items = []
    for block in re.findall(r"(?is)<item>(.*?)</item>", raw):
        def tag(name):
            m = re.search(rf"(?is)<{name}>(.*?)</{name}>", block)
            v = m.group(1) if m else ""
            v = re.sub(r"(?is)<!\[CDATA\[(.*?)\]\]>", r"\1", v)
            return html_to_text(v)
        line = f"{tag('title')} — {tag('description')} ({tag('link')})"
        if must_contain is None or re.search(must_contain, line):
            items.append((line, tag("pubDate") or None))
    return items


def sentences_with_dates(text: str) -> list[tuple[str, str | None]]:
    """拆句，同時記住每句之前最近出現的日期（通常係版本 / 公告日期）。"""
    out, last_date = [], None
    for p in re.split(r"(?<=[.!?。！？])\s+", text):
        p = p.strip()
        dates = DATE_RE.findall(p)
        if 20 <= len(p) <= 600:
            out.append((p, last_date))
        if dates:
            last_date = dates[-1]
    return out


def markdown_lines_with_versions(raw: str) -> list[tuple[str, str | None]]:
    out, ver = [], None
    for line in raw.splitlines():
        if line.startswith("## "):
            ver = line[3:].strip()
            continue
        line = line.strip()
        if 20 <= len(line) <= 600:
            out.append((line, f"版本 {ver}" if ver else None))
    return out


def sid(source_id: str, s: str) -> str:
    norm = re.sub(r"\W+", " ", s.lower()).strip()
    return hashlib.sha1(f"{source_id}|{norm}".encode()).hexdigest()[:16]


def main() -> int:
    now_dt = datetime.now(HKT)
    now = now_dt.isoformat(timespec="seconds")
    state = json.loads(STATE_FILE.read_text("utf-8")) if STATE_FILE.exists() else {"seen": {}}
    old_status = json.loads(STATUS_FILE.read_text("utf-8")) if STATUS_FILE.exists() else {}
    hits = old_status.get("hits", [])
    source_report, new_hits = [], []

    for src in SOURCES:
        sid_src = src["id"]
        first_time = sid_src not in state["seen"]
        seen = set(state["seen"].get(sid_src, []))
        try:
            raw = fetch(src["url"])
            if src["type"] == "rss":
                candidates = rss_items(raw, src.get("must_contain"))
            elif src["type"] == "markdown":
                candidates = markdown_lines_with_versions(raw)
            else:
                candidates = sentences_with_dates(html_to_text(raw))
            matched = [(c, d) for c, d in candidates if KEYWORDS.search(c)]
            for c, d in matched:
                h = sid(sid_src, c)
                if h in seen:
                    continue
                seen.add(h)
                if first_time:  # 第一次只建立基線，唔當新消息
                    continue
                reset_like = bool(RESET_LIKE.search(c)) and not NOT_RESET.search(c)
                new_hits.append({
                    "first_seen": now,
                    "group": src["group"],
                    "source": sid_src,
                    "url": src["url"],
                    "announced": d,  # 公告 / 版本日期（頁面上最近的日期）
                    "mentioned_times": sorted(set(DATE_RE.findall(c) + TIME_RE.findall(c))),  # 內文提到的日期時間
                    "text": c[:500],
                    "looks_like_reset": reset_like,
                })
            state["seen"][sid_src] = sorted(seen)
            source_report.append({"id": sid_src, "group": src["group"], "ok": True,
                                  "matched": len(matched), "baseline_created": first_time})
        except Exception as e:  # 單一來源失敗唔影響其他
            source_report.append({"id": sid_src, "group": src["group"], "ok": False, "error": str(e)[:200]})

    alerts = [h for h in new_hits if h["looks_like_reset"]]
    ALERTS_FILE.write_text(json.dumps(alerts, ensure_ascii=False, indent=2), "utf-8")

    # 冇新嘢、來源狀態冇變、上次檢查未夠 HEARTBEAT_HOURS → 唔改檔，避免頻密 commit
    old_ok = {s["id"]: s["ok"] for s in old_status.get("sources", [])}
    new_ok = {s["id"]: s["ok"] for s in source_report}
    last = old_status.get("checked_at")
    fresh = last and now_dt - datetime.fromisoformat(last) < timedelta(hours=HEARTBEAT_HOURS)
    if not new_hits and old_ok == new_ok and fresh and not os.environ.get("FORCE_WRITE"):
        print(json.dumps({"checked_at": now, "new_this_run": 0, "skipped_write": True}, ensure_ascii=False))
        return 0

    hits = (new_hits + hits)[:MAX_HITS]
    latest = {g: next((h for h in hits if h["looks_like_reset"] and h["group"] == g), None)
              for g in GROUPS}
    status = {
        "checked_at": now,
        "check_interval": "每 15 分鐘檢查；冇新嘢時 checked_at 最多每 3 小時更新一次",
        "new_this_run": len(new_hits),
        "latest_hit_at": hits[0]["first_seen"] if hits else None,
        "latest_reset_like": latest,
        "sources": source_report,
        "hits": hits,
        "note": "只偵測官方公開公告；讀唔到個人帳戶的 reset 倒數。announced=公告/版本日期，mentioned_times=內文提到的時間。",
    }
    STATE_FILE.write_text(json.dumps(state, ensure_ascii=False, indent=1), "utf-8")
    STATUS_FILE.write_text(json.dumps(status, ensure_ascii=False, indent=2), "utf-8")

    md = ["# Antigravity / Claude / Codex 額度公告監察\n", f"最後檢查：{now}（香港時間）\n", "## 來源狀態\n"]
    for s in source_report:
        md.append(f"- [{s['group']}] {s['id']}：{'正常' if s['ok'] else '失敗 ' + s.get('error', '')}")
    md.append("\n## 最新相關公告（新到舊）\n")
    if not hits:
        md.append("暫時未有新公告。")
    for h in hits:
        flag = "🧧 疑似派額度 " if h["looks_like_reset"] else ""
        when = f"公告日期：{h['announced'] or '未知'}；內文時間：{', '.join(h['mentioned_times']) or '冇寫'}"
        md.append(f"- {flag}[{h['group']}] 偵測於 {h['first_seen']}（{when}）{h['text']}")
    STATUS_MD.write_text("\n".join(md) + "\n", "utf-8")

    print(json.dumps({"checked_at": now, "new_this_run": len(new_hits), "alerts": len(alerts),
                      "sources": [(s["id"], s["ok"]) for s in source_report]}, ensure_ascii=False))
    return 0 if any(s["ok"] for s in source_report) else 1


if __name__ == "__main__":
    sys.exit(main())
