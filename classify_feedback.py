"""任務三：分類、排優先。

讀任務二合好的 data/merged.json，連同分類和優先規則，一次交給 Claude Code（claude -p），
請它照固定的 JSON 格式交回：每一筆的類別、為什麼放這一類、是不是跟資料安全有關、為什麼。
排序由程式照規則算，結果每次都一樣：
  第一層：跟資料安全有關的（只指「不該看到的人看得到」），不管幾個人講，
          都排最前面（同一層裡人多的在前）
  第二層：bug（包括資料遺失），講的人越多越前面
  第三層：其他跟產品有關的，依人數
  最後：跟產品無關的（Claude Code 判定的，加上任務二已濾掉的）

輸出：
  data/classified.json      每一筆的類別、優先、為什麼
  data/priority_table.md    一張表

輸入沒變就不再叫 Claude Code，沿用上次的結果。加 --force 強制重跑。

用法：python3 classify_feedback.py [--force]
"""

import hashlib
import json
import os
import subprocess
import sys
from pathlib import Path
import runlog

ROOT = Path(__file__).resolve().parent
DATA_DIR = ROOT / "data"
MERGED_FILE = DATA_DIR / "merged.json"
FILTERED_FILE = DATA_DIR / "filtered.json"
SOURCE_FILES = [DATA_DIR / "github_items.json", DATA_DIR / "forum_items.json"]
CACHE_FILE = DATA_DIR / "classify_cache.json"
OUTPUT_FILE = DATA_DIR / "classified.json"
TABLE_FILE = DATA_DIR / "priority_table.md"

BODY_LIMIT = 300
CLAUDE_TIMEOUT = 900

CATEGORIES = ["bug", "功能需求", "抱怨", "跟別家比較", "稱讚", "使用問題", "跟產品無關"]

TIERS = {
    1: "P1 資料安全",
    2: "P2 bug",
    3: "P3 其他",
    4: "P4 跟產品無關",
}

RESULT_SCHEMA = {
    "type": "object",
    "properties": {
        "items": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "id": {"type": "string"},
                    "category": {"type": "string", "enum": CATEGORIES},
                    "category_reason": {"type": "string"},
                    "data_security": {"type": "boolean"},
                    "security_reason": {"type": "string"},
                },
                "required": ["id", "category", "category_reason", "data_security", "security_reason"],
            },
        },
    },
    "required": ["items"],
}

PROMPT = """你在整理「A 任務板」這套任務管理軟體的使用者回饋。下面每一筆是已經合併好的問題，
有代號、一句話摘要、幾個人講、以及原始貼文的標題和內容。

請對「每一筆」做兩件事，每一筆剛好回一次，不可以漏：

一、category：只能從這七類選一個
  - bug：產品壞掉、跟預期的行為不一樣（閃退、資料錯、功能失效、權限沒擋住等）
  - 功能需求：希望新增或改進某個功能
  - 抱怨：對價格、客服、改版等的不滿，但不是功能壞掉
    只說很慢、很難用，沒有講到哪個功能壞掉的，就算抱怨，不算 bug。
  - 跟別家比較：主要在拿別的產品來比
  - 稱讚：正面回饋
  - 使用問題：在問怎麼用、某功能有沒有、怎麼設定
  - 跟產品無關：跟 A 任務板沒有關係
  一筆同時像兩類時，選最主要的那一類，並在 category_reason 說明為什麼不是另一類。
  category_reason：一兩句話，講為什麼放這一類，要具體提到這筆的內容。

二、data_security：這筆是不是跟資料安全有關
  資料安全「只」指：不該看到資料的人看得到。例如權限沒擋住、分享連結讓沒權限的人打得開。
  資料遺失、資料被清空、匯入時資料不見，都不算資料安全，算一般的 bug。
  登入卡住、功能壞掉、看不清楚，也不算資料安全。
  security_reason：一句話，講為什麼算或不算。

排優先的規則（程式會照這個排，你只要把上面兩個欄位判斷正確）：
  1. 跟資料安全有關的（不該看到的人看得到），不管幾個人講，都排在最前面。
  2. 影響很多人的 bug 接著排，講的人越多越前面。
  3. 其他的依人數排在後面。

資料：
"""


def load_json(path):
    if not path.exists():
        sys.exit(f"找不到 {path.relative_to(ROOT)}，請先跑前面的程式（fetch_github.py、fetch_forum.py、merge_feedback.py）。")
    return json.loads(path.read_text(encoding="utf-8"))


def save_json(path, data):
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    os.replace(tmp, path)


def load_bodies():
    """用連結找回原文內容，讓 Claude Code 判斷得更準。"""
    bodies = {}
    for path in SOURCE_FILES:
        for item in load_json(path):
            bodies[item["url"]] = item["body"]
    return bodies


def build_prompt(groups, bodies):
    lines = []
    for g in groups:
        posts = []
        for p in g["posts"]:
            body = bodies.get(p["url"], "").strip().replace("\r", "")
            if len(body) > BODY_LIMIT:
                body = body[:BODY_LIMIT] + "…"
            posts.append({"source": p["source"], "title": p["title"], "body": body})
        lines.append(json.dumps({
            "id": g["id"], "summary": g["summary"], "people": g["people"], "posts": posts,
        }, ensure_ascii=False))
    return PROMPT + "\n".join(lines) + "\n"


def ask_claude(prompt):
    """一次把整批交給本機已登入的 Claude Code，不開任何工具。"""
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


def check_result(result, ids):
    """每一筆剛好一次，類別只能是那七類。"""
    got = [it["id"] for it in result["items"]]
    problems = []
    unknown = sorted(set(got) - set(ids))
    missing = sorted(set(ids) - set(got))
    repeated = sorted({i for i in got if got.count(i) > 1})
    bad_cat = sorted({it["category"] for it in result["items"]} - set(CATEGORIES))
    if unknown:
        problems.append(f"不存在的代號：{unknown}")
    if missing:
        problems.append(f"漏掉的代號：{missing}")
    if repeated:
        problems.append(f"重複的代號：{repeated}")
    if bad_cat:
        problems.append(f"不在七類裡的類別：{bad_cat}")
    if problems:
        sys.exit("Claude Code 的分類結果不完整，沒有存檔：\n" + "\n".join(problems))


def tier_of(category, data_security):
    if category == "跟產品無關":
        return 4
    if data_security:
        return 1
    if category == "bug":
        return 2
    return 3


def priority_reason(tier, category, people, security_reason):
    if tier == 1:
        return f"跟資料安全有關：{security_reason.rstrip('。.')}。依規則二，不管幾個人講都排最前面（{people} 人講）。"
    if tier == 2:
        return f"bug，{people} 人講。依規則一，bug 排在資料安全之後，講的人越多越前面。"
    if tier == 3:
        return f"{category}，不是 bug 也不涉及資料安全，排在 bug 後面，依人數（{people} 人講）。"
    return "跟產品無關，排最後。"


def write_table(rows):
    def cell(text):
        return str(text).replace("|", "｜").replace("\n", " ")

    counts = {}
    for r in rows:
        counts[r["category"]] = counts.get(r["category"], 0) + 1
    out = [
        "# 分類與優先",
        "",
        "共 " + str(len(rows)) + " 筆：" + "、".join(f"{c} {counts[c]}" for c in CATEGORIES if c in counts),
        "",
        "優先規則：P1 跟資料安全有關，只指不該看到的人看得到（不管人數）→ P2 bug（人多的在前）→ P3 其他（依人數）→ P4 跟產品無關。",
        "",
        "| 排名 | 優先 | 類別 | 問題 | 人數 | 為什麼放這一類 | 為什麼排這個優先 |",
        "|---|---|---|---|---|---|---|",
    ]
    for r in rows:
        title = cell(r["summary"])
        if r.get("uncertain"):
            title = "【不確定】" + title
        title = f"[{title}]({r['posts'][0]['url']})"
        out.append(
            f"| {r['rank']} | {r['priority']} | {r['category']} | {title} | {r['people']} "
            f"| {cell(r['category_reason'])} | {cell(r['priority_reason'])} |"
        )
    out.append("")
    out.append("問題的連結指到第一則原始貼文；每一筆的全部原文連結在 data/classified.json 和 data/merge_report.md。")
    out.append("")
    TABLE_FILE.write_text("\n".join(out), encoding="utf-8")


def main():
    force = "--force" in sys.argv[1:]
    groups = load_json(MERGED_FILE)
    filtered = load_json(FILTERED_FILE)
    bodies = load_bodies()
    for n, g in enumerate(groups, 1):
        g["id"] = f"g{n:02d}"
    ids = [g["id"] for g in groups]

    prompt = build_prompt(groups, bodies)
    input_hash = hashlib.sha256(prompt.encode("utf-8")).hexdigest()
    cache = json.loads(CACHE_FILE.read_text(encoding="utf-8")) if CACHE_FILE.exists() else {}
    if not force and cache.get("input_hash") == input_hash:
        result = cache["result"]
        print("輸入跟上次一樣，沿用上次 Claude Code 的結果（要重跑請加 --force）。")
    else:
        print(f"把 {len(groups)} 筆一次交給 Claude Code 分類…")
        result = ask_claude(prompt)
        check_result(result, ids)
        save_json(CACHE_FILE, {"input_hash": input_hash, "result": result})

    answers = {it["id"]: it for it in result["items"]}
    rows = []
    for g in groups:
        a = answers[g["id"]]
        tier = tier_of(a["category"], a["data_security"])
        rows.append({
            "summary": g["summary"],
            "uncertain": g["uncertain"],
            "people": g["people"],
            "category": a["category"],
            "category_reason": a["category_reason"],
            "data_security": a["data_security"],
            "security_reason": a["security_reason"],
            "tier": tier,
            "priority": TIERS[tier],
            "priority_reason": priority_reason(tier, a["category"], g["people"], a["security_reason"]),
            "posts": g["posts"],
        })

    # 任務二已經濾掉的，也列進表裡，類別是「跟產品無關」。
    for f in filtered:
        rows.append({
            "summary": f["title"],
            "uncertain": False,
            "people": 1,
            "category": "跟產品無關",
            "category_reason": f"任務二已濾掉：{f['reason']}",
            "data_security": False,
            "security_reason": "",
            "tier": 4,
            "priority": TIERS[4],
            "priority_reason": priority_reason(4, "跟產品無關", 1, ""),
            "posts": [{k: f[k] for k in ("id", "source", "title", "created_at", "url")}],
        })

    # 同一層裡人多的在前；人數一樣時，確定的排在不確定的前面。
    rows.sort(key=lambda r: (r["tier"], -r["people"], r["uncertain"]))
    for n, r in enumerate(rows, 1):
        r["rank"] = n

    save_json(OUTPUT_FILE, rows)
    write_table(rows)

    print(f"共 {len(rows)} 筆：" + "、".join(
        f"{TIERS[t]} {sum(1 for r in rows if r['tier'] == t)}" for t in TIERS))
    print(f"表在：{TABLE_FILE.relative_to(ROOT)}")


if __name__ == "__main__":
    runlog.run(main)
