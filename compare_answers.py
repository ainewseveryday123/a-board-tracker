"""比對：把人工標的答案（answer-key.csv）跟工具的分類結果一則一則比。

answer-key.csv 的格式（下面是虛構的範例，不是真的答案）：
  編號,我標的類別
  issue-99,bug           → GitHub issue #99
  discussion-98,功能需求  → GitHub discussion #98
  fo97,稱讚              → 論壇貼文 fo97

工具是「合併後的一筆」一起分類，所以每則貼文的類別，就是它被合進去的那一筆的類別。
- 被當成「同一個人重複貼」刪掉的貼文，跟著它重複的那一篇算。
- 任務二濾掉的貼文，工具的類別是「跟產品無關」。

只讀資料，不改任何結果，不叫 Claude Code。

輸出：data/answer_check.html
用法：python3 compare_answers.py [答案檔，預設 answer-key.csv]
"""

import csv
import html
import json
import re
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path
import runlog

ROOT = Path(__file__).resolve().parent
DATA_DIR = ROOT / "data"
CLASSIFIED_FILE = DATA_DIR / "classified.json"
DUPLICATES_FILE = DATA_DIR / "duplicates.json"
OUTPUT_FILE = DATA_DIR / "answer_check.html"

GITHUB_REPO_URL = "https://github.com/ainewseveryday123/a-board-demo"
FORUM_POST_URL = "https://ainewseveryday123.github.io/a-board-demo/index.html#"
CATEGORIES = ["bug", "功能需求", "抱怨", "跟別家比較", "稱讚", "使用問題", "跟產品無關"]


def load_json(path):
    if not path.exists():
        sys.exit(f"找不到 {path.relative_to(ROOT)}，請先跑到 classify_feedback.py 為止。")
    return json.loads(path.read_text(encoding="utf-8"))


def read_answers(path):
    if not path.exists():
        sys.exit(f"找不到答案檔 {path}")
    with path.open(encoding="utf-8-sig", newline="") as f:
        reader = csv.reader(f)
        header = next(reader, None)
        if not header or len(header) < 2:
            sys.exit("答案檔的第一行應該是：編號,我標的類別")
        answers = []
        for n, row in enumerate(reader, 2):
            if not row or not row[0].strip():
                continue
            if len(row) < 2:
                sys.exit(f"答案檔第 {n} 行少了類別：{row}")
            answers.append({"line": n, "key": row[0].strip(), "label": row[1].strip()})
    return answers


def key_to_url(key):
    """答案檔的編號 → 貼文連結。認不得的回傳 None。"""
    m = re.fullmatch(r"(issue|discussion)-(\d+)", key, flags=re.IGNORECASE)
    if m:
        kind = "issues" if m.group(1).lower() == "issue" else "discussions"
        return f"{GITHUB_REPO_URL}/{kind}/{m.group(2)}"
    if re.fullmatch(r"fo\d+", key, flags=re.IGNORECASE):
        return FORUM_POST_URL + key.lower()
    return None


def compare(answer_file):
    """一則一則比，回傳每一則的結果，並產生網頁表格。check_classification.py 也用這個。"""
    answers = read_answers(answer_file)
    rows = load_json(CLASSIFIED_FILE)
    duplicates = load_json(DUPLICATES_FILE)

    by_url = {}
    for r in rows:
        for p in r["posts"]:
            by_url[p["url"]] = (r, p)
    dup_of = {d["removed"]["url"]: d["kept"] for d in duplicates}

    results = []
    for a in answers:
        res = {**a, "tool": None, "reason": "", "summary": "", "note": "", "url": None, "title": ""}
        url = key_to_url(a["key"])
        res["url"] = url
        if a["label"] not in CATEGORIES:
            res["note"] = f"我標的類別「{a['label']}」不在七類裡。"
        if url is None:
            res["note"] = (res["note"] + " " if res["note"] else "") + "編號格式認不得。"
        else:
            hit = by_url.get(url)
            if hit is None and url in dup_of:
                kept = dup_of[url]
                hit = by_url.get(kept["url"])
                if hit:
                    res["note"] = f"這則是同一個人重複貼的，工具刪掉它、留下 {kept['id'].removeprefix('forum-')}，所以跟著那一篇算。"
            if hit is None:
                res["note"] = (res["note"] + " " if res["note"] else "") + "工具的結果裡找不到這則貼文。"
            else:
                r, p = hit
                res.update(tool=r["category"], reason=r["category_reason"], summary=r["summary"],
                           title=p["title"], group_size=len(r["posts"]))
        res["match"] = res["tool"] is not None and res["tool"] == a["label"]
        results.append(res)

    write_html(results, answer_file)
    return results


def main():
    answer_file = Path(sys.argv[1]) if len(sys.argv) > 1 else ROOT / "answer-key.csv"
    results = compare(answer_file)

    compared = [r for r in results if r["tool"] is not None]
    hits = sum(r["match"] for r in compared)
    print(f"比對 {len(compared)} 則（答案檔共 {len(results)} 則），對 {hits} 則，"
          f"正確率 {hits / len(compared):.0%}" if compared else "沒有可以比對的貼文。")
    for r in results:
        if not r["match"]:
            print(f"  ✗ {r['key']}：我標「{r['label']}」，工具分「{r['tool'] or '—'}」 {r['note']}")
    print(f"表在：{OUTPUT_FILE.relative_to(ROOT)}")


CSS = """
:root{--bg:#f6f7f9;--card:#fff;--text:#1d1f23;--muted:#5f6670;--line:#e3e6ea;--accent:#2f62d0;--red:#b42318;--red-bg:#fdecea;--green:#1f7a4d}
@media (prefers-color-scheme:dark){:root{--bg:#15171a;--card:#1e2125;--text:#e7e9ec;--muted:#a1a7b0;--line:#30343a;--accent:#7fa6ff;--red:#ff9b8f;--red-bg:#3a1f1c;--green:#86d4ab}}
*{box-sizing:border-box}
body{margin:0;background:var(--bg);color:var(--text);font:15px/1.6 -apple-system,"PingFang TC","Noto Sans TC","Microsoft JhengHei",sans-serif}
main{max-width:1180px;margin:0 auto;padding:24px 20px 48px}
h1{font-size:22px;margin:0 0 4px}
h2{font-size:17px;margin:26px 0 8px}
.meta{color:var(--muted);font-size:13.5px}
.score{display:flex;gap:10px;flex-wrap:wrap;margin:16px 0}
.box{background:var(--card);border:1px solid var(--line);border-radius:8px;padding:8px 16px}
.box b{display:block;font-size:24px;font-variant-numeric:tabular-nums}
.box.bad{border-color:var(--red);background:var(--red-bg);color:var(--red)}
table{border-collapse:collapse;width:100%;background:var(--card);font-size:14px}
th,td{border:1px solid var(--line);padding:7px 9px;text-align:left;vertical-align:top}
th{background:var(--bg);position:sticky;top:0}
td.c{text-align:center;white-space:nowrap;font-variant-numeric:tabular-nums}
tr.miss td{background:var(--red-bg)}
tr.miss td.mark,tr.miss td.tool{color:var(--red);font-weight:700}
td.mark{color:var(--green);font-weight:700}
.sub{color:var(--muted);font-size:12.5px;display:block;margin-top:2px}
a{color:var(--accent)}
.toggle{margin:8px 0;font-size:14px}
"""


def e(text):
    return html.escape(str(text))


def write_html(results, answer_file):
    compared = [r for r in results if r["tool"] is not None]
    hits = sum(r["match"] for r in compared)
    misses = [r for r in results if not r["match"]]
    rate = f"{hits / len(compared):.0%}" if compared else "—"
    now = datetime.now(timezone(timedelta(hours=8))).strftime("%Y/%m/%d %H:%M")

    # 每一類各對幾則（以我標的類別為準）
    per_cat = []
    for c in CATEGORIES:
        items = [r for r in compared if r["label"] == c]
        if items:
            ok = sum(r["match"] for r in items)
            per_cat.append(f"<tr><td>{e(c)}</td><td class='c'>{len(items)}</td><td class='c'>{ok}</td>"
                           f"<td class='c'>{ok / len(items):.0%}</td></tr>")

    trs = []
    for r in results:
        link = f'<a href="{e(r["url"])}" target="_blank" rel="noopener">{e(r["key"])}</a>' if r["url"] else e(r["key"])
        title = f'<span class="sub">{e(r["title"])}</span>' if r["title"] else ""
        summary = ""
        if r["summary"]:
            size = r.get("group_size", 1)
            summary = e(r["summary"]) + (f'<span class="sub">跟另外 {size - 1} 則合成一筆，一起分類</span>' if size > 1 else "")
        note = f'<span class="sub">{e(r["note"])}</span>' if r["note"] else ""
        trs.append(
            f'<tr class="{"hit" if r["match"] else "miss"}">'
            f'<td class="c mark">{"✓" if r["match"] else "✗"}</td>'
            f"<td>{link}{title}</td>"
            f'<td>{e(r["label"])}</td>'
            f'<td class="tool">{e(r["tool"] or "—")}</td>'
            f"<td>{summary}</td>"
            f'<td>{e(r["reason"])}{note}</td></tr>'
        )

    page = f"""<!doctype html>
<html lang="zh-Hant"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>分類比對：人工答案 vs 工具</title><style>{CSS}</style></head><body><main>
<h1>分類比對：我標的答案 vs 工具分的</h1>
<div class="meta">答案檔：{e(answer_file.name)}・產生時間：{now}（台北時間）・工具的結果來自 data/classified.json</div>
<div class="score">
<div class="box"><b>{rate}</b>正確率</div>
<div class="box"><b>{hits} / {len(compared)}</b>對得上</div>
<div class="box{' bad' if misses else ''}"><b>{len(misses)}</b>對不上</div>
</div>
<h2>每一類對了幾則（照我標的類別）</h2>
<table style="width:auto"><thead><tr><th>我標的類別</th><th>幾則</th><th>對幾則</th><th>正確率</th></tr></thead>
<tbody>{''.join(per_cat)}</tbody></table>
<h2>一則一則比</h2>
<label class="toggle"><input type="checkbox" id="only-miss"> 只看對不上的（{len(misses)}）</label>
<table><thead><tr><th></th><th>編號</th><th>我標的</th><th>工具分的</th><th>工具把它合進哪一筆</th><th>工具當時寫的理由</th></tr></thead>
<tbody>{''.join(trs)}</tbody></table>
</main>
<script>
document.getElementById('only-miss').addEventListener('change',function(ev){{
  [].forEach.call(document.querySelectorAll('tr.hit'),function(tr){{tr.hidden=ev.target.checked;}});
}});
</script></body></html>"""
    OUTPUT_FILE.write_text(page, encoding="utf-8")


if __name__ == "__main__":
    runlog.run(main)
