"""任務五：產生報告網頁（一頁 HTML，直接用瀏覽器打開）。

版面照 docs/stories.md：
  1. 這週最該處理的三件事（工程主管：緊急的排最上面）
  2. 最多人講的問題（PM：合併重複回報後的人數排行）
  3. 這週新進來的回報（客服：先準備回覆）
  4. 全部的清單，照類別分開，優先高的在上面

每一筆五格：誰遇到、摘要、一個月內有多少類似的案例、建議的處理方式、連回原始貼文。
「誰遇到」和每一筆的「建議的處理方式」一次交給 Claude Code（claude -p）用白話寫；
前五名的建議從任務四評估過的做法裡挑。任務四的完整比較（含技術細節）留在 data/suggestions.md，
報告上不放，避免術語。

報告上不顯示發文者帳號：產生前會把已知的帳號從文字裡拿掉，產生後再檢查一次，
有漏就不存檔。

讀前面各步驟的結果，不改它們。

輸出：data/report.html
用法：python3 build_report.py [--force]
"""

import hashlib
import html
import json
import os
import plistlib
import re
import subprocess
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path
import runlog

ROOT = Path(__file__).resolve().parent
DATA_DIR = ROOT / "data"
CLASSIFIED_FILE = DATA_DIR / "classified.json"
SUGGESTIONS_FILE = DATA_DIR / "suggestions.json"
MERGED_FILE = DATA_DIR / "merged.json"
GITHUB_FILE = DATA_DIR / "github_items.json"
FORUM_FILE = DATA_DIR / "forum_items.json"
CACHE_FILE = DATA_DIR / "report_cache.json"
REPORT_FILE = DATA_DIR / "report.html"

TOP_N = 3
URGENT_MIN_PEOPLE = 3  # 故障要幾個人以上回報才算「緊急」；資料外洩一律算緊急
POPULAR_N = 10
CLAUDE_TIMEOUT = 900
LOCAL_TZ = timezone(timedelta(hours=8))  # 台北時間
FETCH_STATES = [("GitHub", DATA_DIR / "github_state.json"), ("論壇", DATA_DIR / "forum_state.json")]
# 排程（schedule.sh）的設定檔。設定檔在，報告寫「下一次大約 X 點」，間隔照設定檔裡的秒數；
# 用 ./schedule.sh remove 拿掉之後，報告自動改寫「還沒有排程」。
SCHEDULE_PLIST = Path.home() / "Library/LaunchAgents/com.aicourse.a-board-tracker.hourly.plist"


def schedule_interval():
    """排程多久跑一次（timedelta）。沒有排程回傳 None。"""
    try:
        with SCHEDULE_PLIST.open("rb") as f:
            seconds = plistlib.load(f).get("StartInterval")
    except (OSError, plistlib.InvalidFileException):
        return None
    return timedelta(seconds=seconds) if seconds else None

# 白話的名稱：不出現 P1、tier、bug 這種詞。
CATEGORY_LABEL = {
    "bug": "故障",
    "功能需求": "功能需求",
    "抱怨": "抱怨",
    "使用問題": "使用問題",
    "跟別家比較": "跟別家比較",
    "稱讚": "稱讚",
    "跟產品無關": "跟產品無關",
}
CATEGORY_ORDER = ["bug", "功能需求", "抱怨", "使用問題", "跟別家比較", "稱讚", "跟產品無關"]
TIER_LABEL = {1: "最優先：資料外洩", 2: "優先：故障", 3: "一般", 4: "不用處理"}
SOURCE_LABEL = {"GitHub Issue": "GitHub", "GitHub Discussion": "GitHub 討論區", "論壇": "論壇"}

RESULT_SCHEMA = {
    "type": "object",
    "properties": {
        "items": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "id": {"type": "string"},
                    "who": {"type": "string"},
                    "handling": {"type": "string"},
                },
                "required": ["id", "who", "handling"],
            },
        },
    },
    "required": ["items"],
}

PROMPT = """你在幫「A 任務板」（任務管理軟體，有網頁版和 iOS／Android App）寫給 PM、客服、工程主管看的回饋報告。
下面每一筆是已經合併、分類、排好優先的問題。請對「每一筆」寫兩格，每一筆剛好回一次：

- who（誰遇到）：哪一類使用者會遇到，例如「用 iPhone、iPad App 並更新到 3.2.1 的人」「設了私人專案的團隊」。
  寫族群，不寫任何人的名字、帳號、公司、聯絡方式。原文看不出範圍時寫「回報的使用者」。
- handling（建議的處理方式）：一到兩句白話，講下一步該做什麼、由誰做（工程、客服、PM）。
  有附「已評估的做法」的，從裡面挑最該先做的寫，不要自己另外想一套。
  稱讚可以寫「轉給相關團隊、不需處理」；使用問題寫客服怎麼回覆；功能需求寫 PM 要不要評估。

用語規則：給不懂技術的人看。不要用 API、伺服器端、回歸測試、P0、cluster 這類術語；
產品功能本身的名稱（例如 SSO、CSV、App、推播）可以用。不要提任何人的名字或帳號。全部用繁體中文。

資料：
"""


def load_json(path):
    if not path.exists():
        sys.exit(f"找不到 {path.relative_to(ROOT)}，請先跑前面的程式。")
    return json.loads(path.read_text(encoding="utf-8"))


def save_json(path, data):
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    os.replace(tmp, path)


def known_handles():
    """所有發文者帳號：論壇的 author，加上 GitHub 內文裡的「回報者：xxx」。"""
    handles = {it["author"] for it in load_json(FORUM_FILE) if it.get("author")}
    for it in load_json(GITHUB_FILE):
        handles.update(re.findall(r"回報者[:：]\s*(\S+)", it["body"]))
    return {h for h in handles if len(h) >= 3}


def scrub(text, handles):
    """把文字裡的帳號換掉。"""
    for h in sorted(handles, key=len, reverse=True):
        text = re.sub(re.escape(h), "回報的使用者", text, flags=re.IGNORECASE)
    return text


def parse_time(s):
    return datetime.strptime(s, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc)


def ask_claude(prompt):
    cmd = [
        "claude", "-p",
        "--output-format", "json",
        "--json-schema", json.dumps(RESULT_SCHEMA),
        "--tools", "",
        "--strict-mcp-config",
        "--no-session-persistence",
    ]
    try:
        proc = subprocess.run(cmd, input=prompt, capture_output=True, text=True, timeout=CLAUDE_TIMEOUT)
    except FileNotFoundError:
        sys.exit("找不到 claude 指令，請確認 Claude Code 已安裝並登入。")
    except subprocess.TimeoutExpired:
        sys.exit(f"Claude Code 超過 {CLAUDE_TIMEOUT} 秒沒回應。")
    if proc.returncode != 0:
        sys.exit(f"Claude Code 執行失敗（exit {proc.returncode}）：{proc.stderr.strip()[:500]}")
    try:
        out = json.loads(proc.stdout)
    except json.JSONDecodeError:
        sys.exit("Claude Code 回傳的不是 JSON。")
    if out.get("is_error") or not out.get("structured_output"):
        sys.exit(f"Claude Code 沒有回傳結果：{out.get('subtype')} {str(out.get('result'))[:300]}")
    return out["structured_output"]


def get_who_and_handling(rows, suggestions, handles, force):
    """沒被濾掉的每一筆，一次交給 Claude Code 寫「誰遇到」和「建議的處理方式」。"""
    targets = [r for r in rows if r["tier"] != 4]
    lines = []
    for r in targets:
        entry = {
            "id": r["id"],
            "summary": r["summary"],
            "category": CATEGORY_LABEL[r["category"]],
            "people": r["people"],
            "posts": [p["title"] for p in r["posts"]],
        }
        if r["rank"] in suggestions:
            entry["已評估的做法"] = [
                {"方向": a["direction"], "做法": a["approach"], "代價": a["cost"]}
                for a in suggestions[r["rank"]]["approaches"]
            ]
        lines.append(scrub(json.dumps(entry, ensure_ascii=False), handles))
    prompt = PROMPT + "\n".join(lines) + "\n"

    input_hash = hashlib.sha256(prompt.encode("utf-8")).hexdigest()
    cache = json.loads(CACHE_FILE.read_text(encoding="utf-8")) if CACHE_FILE.exists() else {}
    if not force and cache.get("input_hash") == input_hash:
        print("輸入跟上次一樣，沿用上次 Claude Code 寫的「誰遇到」和「建議」（要重跑請加 --force）。")
        return {it["id"]: it for it in cache["result"]["items"]}

    print(f"把 {len(targets)} 筆一次交給 Claude Code 寫「誰遇到」和「建議」…")
    result = ask_claude(prompt)
    got = [it["id"] for it in result["items"]]
    want = [r["id"] for r in targets]
    if sorted(got) != sorted(want):
        missing = sorted(set(want) - set(got))
        extra = sorted(set(got) - set(want))
        sys.exit(f"Claude Code 的結果對不上，沒有存檔。漏掉：{missing}；多出：{extra}")
    if any(not it["who"].strip() or not it["handling"].strip() for it in result["items"]):
        sys.exit("Claude Code 有幾筆沒填「誰遇到」或「建議」，沒有存檔。")
    save_json(CACHE_FILE, {"input_hash": input_hash, "result": result})
    return {it["id"]: it for it in result["items"]}


def why_top(r, bug_rows):
    """白話寫「為什麼排在這裡」。"""
    if r["tier"] == 1:
        reason = r["security_reason"].rstrip("。. ")
        return f"{reason}。只要是不該看到的人看得到資料，不管幾個人回報都先處理。目前 {r['people']} 人回報。"
    if r["tier"] == 2:
        most = max(b["people"] for b in bug_rows)
        if r["people"] == most:
            return f"{r['people']} 個人回報，是目前最多人遇到的故障。故障排在功能需求和其他意見前面，回報的人越多越前面。"
        return f"{r['people']} 個人回報的故障。故障排在功能需求和其他意見前面，回報的人越多越前面。"
    return f"{r['people']} 個人提到。前面沒有更緊急的資料外洩或故障，所以排到這裡。"


# ---------- HTML ----------

CSS = """
:root{--bg:#f6f7f9;--card:#fff;--text:#1d1f23;--muted:#5f6670;--line:#e3e6ea;--accent:#2f62d0;
--red:#b42318;--red-bg:#fdecea;--amber:#8a5a00;--amber-bg:#fff4dc;--gray-bg:#eef0f3;--green:#1f7a4d;--green-bg:#e7f5ee}
@media (prefers-color-scheme:dark){:root{--bg:#15171a;--card:#1e2125;--text:#e7e9ec;--muted:#a1a7b0;--line:#30343a;
--accent:#7fa6ff;--red:#ff9b8f;--red-bg:#3a1f1c;--amber:#f3cd7a;--amber-bg:#3a2f14;--gray-bg:#2a2e33;--green:#86d4ab;--green-bg:#183026}}
*{box-sizing:border-box}
body{margin:0;background:var(--bg);color:var(--text);font:16px/1.65 -apple-system,"PingFang TC","Noto Sans TC","Microsoft JhengHei",sans-serif}
a{color:var(--accent)}
header{background:var(--card);border-bottom:1px solid var(--line)}
.wrap{max-width:1040px;margin:0 auto;padding:0 20px}
header .wrap{padding-top:22px;padding-bottom:18px}
h1{margin:0;font-size:24px}
.updated{display:flex;flex-wrap:wrap;gap:4px 18px;font-size:13.5px;color:var(--muted);background:var(--bg);border:1px solid var(--line);border-radius:8px;padding:6px 12px;margin-bottom:12px}
.updated b{color:var(--text);font-weight:600}
.meta{color:var(--muted);font-size:14px;margin-top:4px}
.stats{display:flex;flex-wrap:wrap;gap:10px;margin-top:14px}
.stat{background:var(--bg);border:1px solid var(--line);border-radius:8px;padding:8px 14px;font-size:14px}
.stat b{font-size:20px;display:block;font-variant-numeric:tabular-nums}
nav{display:flex;flex-wrap:wrap;gap:6px 16px;margin-top:14px;font-size:14px}
section{margin:28px 0}
h2{font-size:20px;margin:0 0 4px}
.lead{color:var(--muted);font-size:14px;margin:0 0 14px}
h3{font-size:17px;margin:22px 0 10px;padding-bottom:6px;border-bottom:1px solid var(--line)}
.card{background:var(--card);border:1px solid var(--line);border-radius:10px;padding:16px 18px;margin-bottom:12px}
.card.top{border-left:5px solid var(--red)}
.card.top.t2{border-left-color:var(--amber)}
.card-head{display:flex;gap:10px;align-items:flex-start}
.num{flex:none;width:30px;height:30px;border-radius:50%;background:var(--red);color:#fff;display:flex;align-items:center;justify-content:center;font-weight:700}
.card.t2 .num{background:var(--amber)}
.title{font-size:17px;font-weight:600;margin:0}
.tags{display:flex;flex-wrap:wrap;gap:6px;margin-top:6px}
.tag{font-size:12.5px;padding:1px 9px;border-radius:999px;background:var(--gray-bg);color:var(--muted)}
.tag.t1{background:var(--red-bg);color:var(--red)}
.tag.t2{background:var(--amber-bg);color:var(--amber)}
.tag.new{background:var(--green-bg);color:var(--green)}
.why{background:var(--bg);border-radius:8px;padding:8px 12px;margin:10px 0 0;font-size:14.5px}
dl{display:grid;grid-template-columns:150px 1fr;gap:6px 14px;margin:12px 0 0}
dt{color:var(--muted);font-size:14px}
dd{margin:0}
ul.posts{margin:0;padding-left:18px}
ul.posts li{margin:2px 0}
.src{color:var(--muted);font-size:13px}
details{margin-top:10px}
summary{cursor:pointer;color:var(--accent);font-size:14px}
table{border-collapse:collapse;width:100%;font-size:14px;margin-top:8px}
th,td{border:1px solid var(--line);padding:7px 9px;text-align:left;vertical-align:top}
th{background:var(--bg);font-weight:600}
td.n{text-align:right;font-variant-numeric:tabular-nums;white-space:nowrap}
.note{color:var(--muted);font-size:13px;margin-top:6px}
.urgent-badge{display:inline-block;font-size:12.5px;font-weight:700;padding:1px 9px;border-radius:999px;background:var(--red);color:#fff;white-space:nowrap}
@media (prefers-color-scheme:dark){.urgent-badge{color:#1e2125}}
.card.urgent{border-color:var(--red);box-shadow:inset 4px 0 0 var(--red)}
.stat.urgent{border-color:var(--red);background:var(--red-bg);color:var(--red)}
.filters{display:flex;flex-wrap:wrap;gap:8px;align-items:center;margin:0 0 6px;position:sticky;top:0;background:var(--bg);padding:10px 0;z-index:1}
.filters button{font:inherit;font-size:14px;padding:5px 12px;border-radius:999px;border:1px solid var(--line);background:var(--card);color:var(--text);cursor:pointer}
.filters button[aria-pressed="true"]{background:var(--accent);border-color:var(--accent);color:#fff}
@media (prefers-color-scheme:dark){.filters button[aria-pressed="true"]{color:#15171a}}
.filters button:focus-visible,.only-urgent input:focus-visible{outline:2px solid var(--accent);outline-offset:2px}
.only-urgent{font-size:14px;margin-left:6px;display:flex;align-items:center;gap:5px;cursor:pointer}
.empty{color:var(--muted)}
[hidden]{display:none!important}
footer{color:var(--muted);font-size:13px;padding:24px 0 40px}
@media (max-width:640px){dl{grid-template-columns:1fr}dt{margin-top:6px}}
/* 手機：表格太寬，每一列改成一張卡片。問題放最上面，其他欄位寫成「欄名：內容」。 */
@media (max-width:640px){
.wrap{padding:0 16px}
.card{padding:14px}
table.rt,.rt tbody,.rt tr,.rt td{display:block;width:100%}
.rt thead{position:absolute;width:1px;height:1px;overflow:hidden;clip:rect(0 0 0 0)}
.rt tr{display:flex;flex-direction:column;background:var(--card);border:1px solid var(--line);border-radius:10px;padding:12px 14px;margin-bottom:10px}
.rt td{border:0;padding:2px 0;text-align:left}
.rt td.main{order:-1;font-size:15.5px;font-weight:600;margin-bottom:4px}
.rt td[data-label]::before{content:attr(data-label) "：";color:var(--muted);font-size:13.5px}
.rt td.n{white-space:normal}
.filters{flex-wrap:nowrap;overflow-x:auto;-webkit-overflow-scrolling:touch}
.filters button,.only-urgent{flex:none;white-space:nowrap}
}
"""


# 篩選：只在瀏覽器裡切換顯示，不連網、不存資料。沒有開 JavaScript 時全部照常顯示。
FILTER_JS = """
(function(){
  var btns=[].slice.call(document.querySelectorAll('.filters button'));
  var only=document.getElementById('only-urgent');
  var cats=[].slice.call(document.querySelectorAll('#all .cat'));
  var empty=document.getElementById('empty');
  var current='all';
  function apply(){
    var shown=0;
    cats.forEach(function(c){
      var catOk=current==='all'||c.dataset.cat===current, n=0;
      [].forEach.call(c.querySelectorAll('.card'),function(card){
        var ok=catOk&&(!only.checked||card.dataset.urgent==='1');
        card.hidden=!ok; if(ok)n++;
      });
      c.hidden=n===0; shown+=n; c.querySelector('.cnt').textContent=n;
    });
    empty.hidden=shown>0;
    btns.forEach(function(b){b.setAttribute('aria-pressed',b.dataset.cat===current?'true':'false');});
  }
  btns.forEach(function(b){b.addEventListener('click',function(){current=b.dataset.cat;apply();});});
  only.addEventListener('change',apply);
  // 從上面的表格點到被篩掉的項目時，先把篩選清掉，才看得到。
  function reveal(){
    var t=location.hash&&document.getElementById(location.hash.slice(1));
    if(t&&t.closest('#all')&&(t.hidden||t.closest('.cat').hidden)){current='all';only.checked=false;apply();t.scrollIntoView();}
  }
  window.addEventListener('hashchange',reveal);
  apply();
})();
"""


def e(text):
    return html.escape(str(text))


def fmt_date(s):
    return parse_time(s).astimezone(LOCAL_TZ).strftime("%m/%d")


def month_count(r, now):
    cutoff = now - timedelta(days=30)
    recent = [p for p in r["posts"] if parse_time(p["created_at"]) >= cutoff]
    by_src = {}
    for p in recent:
        label = "GitHub" if p["source"].startswith("GitHub") else "論壇"
        by_src[label] = by_src.get(label, 0) + 1
    detail = "、".join(f"{k} {v}" for k, v in by_src.items())
    return len(recent), detail


URGENT_BADGE = '<span class="urgent-badge" title="資料外洩，或 {n} 人以上回報的故障">⚠ 緊急</span>'


def urgent_badge(r):
    return URGENT_BADGE.format(n=URGENT_MIN_PEOPLE) if r["urgent"] else ""


def tags_html(r, now):
    out = [urgent_badge(r),f'<span class="tag t{r["tier"]}">{e(TIER_LABEL[r["tier"]])}</span>',
           f'<span class="tag">{e(CATEGORY_LABEL[r["category"]])}</span>']
    if r["is_new"]:
        out.append('<span class="tag new">這週有新回報</span>')
    if r["uncertain"]:
        out.append('<span class="tag">合併方式待確認</span>')
    return '<div class="tags">' + "".join(out) + "</div>"


def five_fields(r, now):
    n, detail = month_count(r, now)
    count = f"{n} 則" + (f"（{detail}）" if detail else "")
    if r["people"] != n:
        count += f"，{r['people']} 個人"
    posts = "".join(
        f'<li><a href="{e(p["url"])}" target="_blank" rel="noopener">{e(p["title"])}</a> '
        f'<span class="src">{e(SOURCE_LABEL.get(p["source"], p["source"]))}・{fmt_date(p["created_at"])}</span></li>'
        for p in r["posts"]
    )
    rows = [
        ("誰遇到", e(r["who"])),
        ("摘要", e(r["summary"])),
        ("一個月內類似的案例", e(count)),
        ("建議的處理方式", e(r["handling"])),
        ("原始貼文", f'<ul class="posts">{posts}</ul>'),
    ]
    out = "<dl>" + "".join(f"<dt>{k}</dt><dd>{v}</dd>" for k, v in rows) + "</dl>"
    if r["uncertain"] and r.get("merge_reason"):
        out += f'<p class="note">合併方式待確認：{e(r["merge_reason"])}</p>'
    return out


def update_info(now):
    """報告最上面那一行：最後更新、這次抓了幾則、下一次大概什麼時候。"""
    fetched, last_runs, unknown = [], [], False
    for label, path in FETCH_STATES:
        state = json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}
        if state.get("last_run"):
            last_runs.append(parse_time(state["last_run"]))
        if "last_new" in state:
            fetched.append(f"{label} {state['last_new']} 則")
        else:
            unknown = True  # 舊版的抓資料程式沒記這個數字
    fetch_text = "、".join(fetched) if fetched and not unknown else "沒有紀錄"
    last_fetch = max(last_runs) if last_runs else None
    if last_fetch:
        fetch_text += f"（{last_fetch.astimezone(LOCAL_TZ).strftime('%m/%d %H:%M')} 抓的）"

    interval = schedule_interval()
    if interval and last_fetch:
        nxt = (last_fetch + interval).astimezone(LOCAL_TZ)
        next_text = f"大約 {nxt.strftime('%m/%d %H:%M')}"
    else:
        next_text = "還沒有排程，有人手動跑才會更新"
    return [
        ("最後更新", now.astimezone(LOCAL_TZ).strftime("%Y/%m/%d %H:%M") + "（台北時間）"),
        ("這次新抓到", fetch_text),
        ("下一次更新", next_text),
    ]


def build_html(rows, top, now, counts):
    parts = []
    updated = "".join(f'<span><b>{e(k)}：</b>{e(v)}</span>' for k, v in update_info(now))
    parts.append(f"""<!doctype html>
<html lang="zh-Hant"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>使用者回饋報告 {now.astimezone(LOCAL_TZ).strftime('%Y/%m/%d')}</title>
<style>{CSS}</style></head><body>
<header><div class="wrap">
<div class="updated">{updated}</div>
<h1>使用者回饋報告</h1>
<div class="meta">來源：GitHub 和論壇・同一個問題的多則回報已經合成一筆</div>
<div class="stats">
<div class="stat urgent"><b>{counts['urgent']}</b>個緊急的故障</div>
<div class="stat"><b>{counts['posts']}</b>則回報</div>
<div class="stat"><b>{counts['groups']}</b>個不同的問題</div>
<div class="stat"><b>{counts['security']}</b>個資料外洩</div>
<div class="stat"><b>{counts['bugs']}</b>個故障</div>
<div class="stat"><b>{counts['new']}</b>個問題這週有新回報</div>
</div>
<nav><a href="#top3">這週最該處理的三件事</a><a href="#popular">最多人講的問題</a><a href="#new">這週新進來的回報</a><a href="#all">全部的清單</a></nav>
</div></header>
<main class="wrap">""")

    # 1. 這週最該處理的三件事
    parts.append('<section id="top3"><h2>這週最該處理的三件事</h2>'
                 '<p class="lead">照優先排：先處理資料外洩，再處理故障，回報的人越多越前面。同一個問題只算一次。</p>')
    for n, r in enumerate(top, 1):
        parts.append(
            f'<div class="card top t{r["tier"]}" id="item-{r["id"]}-top"><div class="card-head"><div class="num">{n}</div><div>'
            f'<p class="title">{e(r["summary"])}</p>{tags_html(r, now)}</div></div>'
            f'<p class="why"><b>為什麼排在這裡：</b>{e(r["why"])}</p>{five_fields(r, now)}</div>'
        )
    parts.append("</section>")

    # 2. 最多人講的問題
    product = [r for r in rows if r["tier"] != 4]
    popular = sorted(product, key=lambda r: (-r["people"], r["rank"]))[:POPULAR_N]
    trs = "".join(
        f'<tr><td class="n" data-label="排名">{i}</td><td class="main"><a href="#item-{r["id"]}">{e(r["summary"])}</a> {urgent_badge(r)}</td>'
        f'<td class="n" data-label="幾個人講">{r["people"]} 人</td><td data-label="類別">{e(CATEGORY_LABEL[r["category"]])}</td></tr>'
        for i, r in enumerate(popular, 1)
    )
    parts.append('<section id="popular"><h2>最多人講的問題</h2>'
                 '<p class="lead">重複的回報已經合併，人數是講到這個問題的不同人。給排下一版要先做什麼用。</p>'
                 f'<table class="rt"><thead><tr><th>#</th><th>問題</th><th>幾個人講</th><th>類別</th></tr></thead><tbody>{trs}</tbody></table></section>')

    # 3. 這週新進來的回報
    new_rows = sorted((r for r in product if r["is_new"]), key=lambda r: r["newest"], reverse=True)
    trs = "".join(
        f'<tr><td class="n" data-label="最新一則">{fmt_date(r["newest"])}</td><td class="main"><a href="#item-{r["id"]}">{e(r["summary"])}</a> {urgent_badge(r)}</td>'
        f'<td data-label="類別">{e(CATEGORY_LABEL[r["category"]])}</td><td data-label="建議的處理方式">{e(r["handling"])}</td></tr>'
        for r in new_rows
    )
    parts.append('<section id="new"><h2>這週新進來的回報</h2>'
                 '<p class="lead">最近 7 天有新貼文的問題，最新的在上面。給客服先準備回覆。</p>'
                 f'<table class="rt"><thead><tr><th>最新一則</th><th>問題</th><th>類別</th><th>建議的處理方式</th></tr></thead>'
                 f'<tbody>{trs}</tbody></table></section>')

    # 4. 全部的清單，照類別分開
    parts.append('<section id="all"><h2>全部的清單</h2>'
                 '<p class="lead">照類別分開，每一類裡優先高的在上面。可以只看某一類，或只看緊急的。</p>')
    cats = [c for c in CATEGORY_ORDER if any(r["category"] == c for r in rows)]
    buttons = [f'<button type="button" data-cat="all" aria-pressed="true">全部（{len(rows)}）</button>']
    for cat in cats:
        n = sum(1 for r in rows if r["category"] == cat)
        buttons.append(f'<button type="button" data-cat="{e(cat)}" aria-pressed="false">{e(CATEGORY_LABEL[cat])}（{n}）</button>')
    n_urgent = sum(1 for r in rows if r["urgent"])
    parts.append('<div class="filters" role="group" aria-label="依類別篩選">' + "".join(buttons) +
                 f'<label class="only-urgent"><input type="checkbox" id="only-urgent"> 只看緊急的（{n_urgent}）</label></div>'
                 '<p class="empty" id="empty" hidden>這個類別裡沒有緊急的項目。</p>')
    for cat in cats:
        items = sorted((r for r in rows if r["category"] == cat), key=lambda r: r["rank"])
        parts.append(f'<div class="cat" data-cat="{e(cat)}"><h3>{e(CATEGORY_LABEL[cat])}（<span class="cnt">{len(items)}</span>）</h3>')
        for r in items:
            cls = "card urgent" if r["urgent"] else "card"
            parts.append(f'<div class="{cls}" id="item-{r["id"]}" data-urgent="{1 if r["urgent"] else 0}">'
                         f'<p class="title">{e(r["summary"])}</p>'
                         f'{tags_html(r, now)}{five_fields(r, now)}</div>')
        parts.append("</div>")
    parts.append("</section>")
    parts.append(f"<script>{FILTER_JS}</script>")

    parts.append('</main><footer class="wrap">「跟產品無關」的貼文（徵才、廣告、閒聊等）已先濾掉，列在全部清單的最後，不用處理。'
                 "報告上不顯示發文者帳號。</footer></body></html>")
    return "\n".join(parts)


def main():
    force = "--force" in sys.argv[1:]
    now = datetime.now(timezone.utc)
    handles = known_handles()

    rows = load_json(CLASSIFIED_FILE)
    suggestions = {s["rank"]: s for s in load_json(SUGGESTIONS_FILE)}
    merge_reasons = {g["summary"]: g["reason"] for g in load_json(MERGED_FILE)}

    for r in rows:
        r["id"] = f"{r['rank']:02d}"
        r["newest"] = max(p["created_at"] for p in r["posts"])
        r["is_new"] = parse_time(r["newest"]) >= now - timedelta(days=7)
        r["urgent"] = r["tier"] == 1 or (r["tier"] == 2 and r["people"] >= URGENT_MIN_PEOPLE)
        r["merge_reason"] = merge_reasons.get(r["summary"], "")

    answers = get_who_and_handling(rows, suggestions, handles, force)
    for r in rows:
        if r["tier"] == 4:
            r["who"] = "不適用"
            r["handling"] = "跟產品無關，不用處理。"
        else:
            r["who"] = answers[r["id"]]["who"]
            r["handling"] = answers[r["id"]]["handling"]

    # 最該處理的三件事：優先最高的三個，同一個摘要只算一次。
    product = sorted((r for r in rows if r["tier"] != 4), key=lambda r: r["rank"])
    bug_rows = [r for r in product if r["tier"] == 2]
    top, seen = [], set()
    for r in product:
        if r["summary"] in seen:
            continue
        seen.add(r["summary"])
        r["why"] = why_top(r, bug_rows)
        top.append(r)
        if len(top) == TOP_N:
            break

    counts = {
        "posts": sum(len(r["posts"]) for r in rows if r["tier"] != 4),
        "groups": len(product),
        "security": sum(1 for r in product if r["tier"] == 1),
        "bugs": sum(1 for r in product if r["category"] == "bug"),
        "new": sum(1 for r in product if r["is_new"]),
        "urgent": sum(1 for r in product if r["urgent"]),
    }

    page = build_html(rows, top, now, counts)
    page = scrub(page, handles)

    # 存檔前最後檢查：帳號、email 都不能出現在畫面上的文字裡。
    visible = re.sub(r"<[^>]+>", " ", page)
    leaked = sorted(h for h in handles if h.lower() in visible.lower())
    emails = re.findall(r"[\w.+-]+@[\w-]+\.[\w.]+", visible)
    if leaked or emails:
        sys.exit(f"報告裡還有個人資料，沒有存檔：帳號 {leaked}、email {emails}")

    DATA_DIR.mkdir(exist_ok=True)
    tmp = REPORT_FILE.with_suffix(".html.tmp")
    tmp.write_text(page, encoding="utf-8")
    os.replace(tmp, REPORT_FILE)
    print(f"報告：{len(product)} 個問題（另有 {len(rows) - len(product)} 則跟產品無關），"
          f"最該處理的三件事：" + "／".join(r["summary"][:16] for r in top))
    print(f"存在：{REPORT_FILE.relative_to(ROOT)}")


if __name__ == "__main__":
    runlog.run(main)
