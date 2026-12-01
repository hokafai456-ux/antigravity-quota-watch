"""Antigravity 額度公告監察程式。

定時讀取 Antigravity 官方 changelog / blog，以及 Google 官方 blog RSS，
找出「新出現」而且提到額度（quota / rate limit / usage limit 等）的句子，
結果寫入 status.json 同 STATUS.md，俾 skill 用一次 HTTP 讀取。

只用 Python 標準函式庫，唔需要安裝任何套件。
"""
import hashlib
import html
import json
import re
import sys
import urllib.request
from datetime import datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent
STATE_FILE = ROOT / "state.json"      # 已見過的句子 hash（基線）
STATUS_FILE = ROOT / "status.json"    # 俾 skill 讀的精簡結果
STATUS_MD = ROOT / "STATUS.md"        # 俾人睇的版本

HKT = timezone(timedelta(hours=8))
MAX_HITS = 30

SOURCES = [
    {"id": "changelog", "url": "https://antigravity.google/docs/changelog", "type": "html"},
    {"id": "blog", "url": "https://antigravity.google/blog", "type": "html"},
    {"id": "google-blog-rss", "url": "https://blog.google/rss/", "type": "rss",
     "must_contain": r"(?i)antigravity"},
]

# 同額度有關的關鍵字
KEYWORDS = re.compile(
    r"(?i)\bquotas?\b|\brate[- ]limits?\b|\busage limits?\b|\busage caps?\b|"
    r"\b(?:reset|refresh(?:ed)?)\b[^.]{0,40}\b(?:limits?|quotas?|usage|credits)\b|"
    r"\bAI credits\b|額度|配額"
)
# 特別值得標記：疑似「派額度」字眼
RESET_HINT = re.compile(
    r"(?i)\b(?:reset|refresh(?:ed)?|restor(?:e|ed)|replenish(?:ed)?|bonus|"
    r"higher|increas(?:e|ed)|doubl(?:e|ed))\b"
)


def fetch(url: str) -> str:
    req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0 (antigravity-quota-watch)"})
    with urllib.request.urlopen(req, timeout=30) as r:
        return r.read().decode("utf-8", "ignore")


def html_to_text(raw: str) -> str:
    raw = re.sub(r"(?is)<(script|style|noscript|svg)[^>]*>.*?</\1>", " ", raw)
    raw = re.sub(r"(?i)<br\s*/?>|</(p|li|h[1-6]|div|tr)>", ". ", raw)
    text = html.unescape(re.sub(r"<[^>]+>", " ", raw))
    return " ".join(text.split())


def rss_items(raw: str, must_contain: str | None) -> list[str]:
    items = []
    for block in re.findall(r"(?is)<item>(.*?)</item>", raw):
        def tag(name):
            m = re.search(rf"(?is)<{name}>(.*?)</{name}>", block)
            v = m.group(1) if m else ""
            v = re.sub(r"(?is)<!\[CDATA\[(.*?)\]\]>", r"\1", v)
            return html_to_text(v)
        line = f"{tag('title')} — {tag('description')} ({tag('link')})"
        if must_contain is None or re.search(must_contain, line):
            items.append(line)
    return items


def sentences(text: str) -> list[str]:
    parts = re.split(r"(?<=[.!?。！？])\s+", text)
    return [p.strip() for p in parts if 20 <= len(p.strip()) <= 600]


def sid(source_id: str, s: str) -> str:
    norm = re.sub(r"\W+", " ", s.lower()).strip()
    return hashlib.sha1(f"{source_id}|{norm}".encode()).hexdigest()[:16]


def main() -> int:
    now = datetime.now(HKT).isoformat(timespec="seconds")
    state = json.loads(STATE_FILE.read_text("utf-8")) if STATE_FILE.exists() else {"seen": {}}
    old_status = json.loads(STATUS_FILE.read_text("utf-8")) if STATUS_FILE.exists() else {}
    hits = old_status.get("hits", [])
    source_report = []
    new_hits = []

    for src in SOURCES:
        sid_src = src["id"]
        first_time = sid_src not in state["seen"]
        seen = set(state["seen"].get(sid_src, []))
        try:
            raw = fetch(src["url"])
            if src["type"] == "rss":
                candidates = rss_items(raw, src.get("must_contain"))
            else:
                candidates = sentences(html_to_text(raw))
            matched = [c for c in candidates if KEYWORDS.search(c)]
            for c in matched:
                h = sid(sid_src, c)
                if h in seen:
                    continue
                seen.add(h)
                if not first_time:  # 第一次只建立基線，唔當新消息
                    new_hits.append({
                        "first_seen": now,
                        "source": sid_src,
                        "url": src["url"],
                        "text": c[:500],
                        "looks_like_reset": bool(RESET_HINT.search(c)),
                    })
            state["seen"][sid_src] = sorted(seen)
            source_report.append({"id": sid_src, "ok": True, "matched": len(matched),
                                  "baseline_created": first_time})
        except Exception as e:  # 單一來源失敗唔影響其他
            source_report.append({"id": sid_src, "ok": False, "error": str(e)[:200]})

    hits = (new_hits + hits)[:MAX_HITS]
    latest_reset = next((h for h in hits if h["looks_like_reset"]), None)
    status = {
        "checked_at": now,
        "new_this_run": len(new_hits),
        "latest_hit_at": hits[0]["first_seen"] if hits else None,
        "latest_reset_like": latest_reset,
        "sources": source_report,
        "hits": hits,
        "note": "只偵測官方公開公告；讀唔到個人帳戶的 reset 倒數。",
    }
    STATE_FILE.write_text(json.dumps(state, ensure_ascii=False, indent=1), "utf-8")
    STATUS_FILE.write_text(json.dumps(status, ensure_ascii=False, indent=2), "utf-8")

    md = [f"# Antigravity 額度公告監察\n", f"最後檢查：{now}（香港時間）\n"]
    md.append("## 來源狀態\n")
    for s in source_report:
        md.append(f"- {s['id']}：{'正常' if s['ok'] else '失敗 ' + s.get('error', '')}")
    md.append("\n## 最新相關公告（新到舊）\n")
    if not hits:
        md.append("暫時未有新公告。")
    for h in hits:
        flag = "🧧 疑似派額度 " if h["looks_like_reset"] else ""
        md.append(f"- {flag}[{h['first_seen']}] ({h['source']}) {h['text']}")
    STATUS_MD.write_text("\n".join(md) + "\n", "utf-8")

    print(json.dumps({k: status[k] for k in ("checked_at", "new_this_run", "sources")}, ensure_ascii=False))
    return 0 if any(s["ok"] for s in source_report) else 1


if __name__ == "__main__":
    sys.exit(main())
