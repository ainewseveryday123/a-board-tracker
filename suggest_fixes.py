"""任務四：給排在前面的問題建議做法。

讀任務三排好的 data/classified.json，取前五名，連同原文一起「一次」交給 Claude Code（claude -p），
請它照固定的 JSON 格式交回：每個問題 2～3 種做法，每種都有做法、好處、代價、大概多久。
為了讓做法真的不一樣，每種做法還要標一個「方向」，同一個問題裡方向不能重複，程式會檢查。

只讀任務三的結果，不改分類和排序。

輸出：
  data/suggestions.json   每個問題的建議做法
  data/suggestions.md     給人看的版本，附原文連結

輸入沒變就不再叫 Claude Code，沿用上次的結果。加 --force 強制重跑。

用法：python3 suggest_fixes.py [--force]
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
CLASSIFIED_FILE = DATA_DIR / "classified.json"
SOURCE_FILES = [DATA_DIR / "github_items.json", DATA_DIR / "forum_items.json"]
CACHE_FILE = DATA_DIR / "suggest_cache.json"
OUTPUT_FILE = DATA_DIR / "suggestions.json"
REPORT_FILE = DATA_DIR / "suggestions.md"

TOP_N = 5
BODY_LIMIT = 400
CLAUDE_TIMEOUT = 900

DIRECTIONS = ["先止血", "根本修好", "防止再發生", "改產品設計", "跟使用者溝通"]

RESULT_SCHEMA = {
    "type": "object",
    "properties": {
        "problems": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "id": {"type": "string"},
                    "approaches": {
                        "type": "array",
                        "minItems": 2,
                        "maxItems": 3,
                        "items": {
                            "type": "object",
                            "properties": {
                                "direction": {"type": "string", "enum": DIRECTIONS},
                                "approach": {"type": "string"},
                                "benefit": {"type": "string"},
                                "cost": {"type": "string"},
                                "duration": {"type": "string"},
                            },
                            "required": ["direction", "approach", "benefit", "cost", "duration"],
                        },
                    },
                },
                "required": ["id", "approaches"],
            },
        },
    },
    "required": ["problems"],
}

PROMPT = """你是「A 任務板」這套任務管理軟體（網頁版、iOS／Android App）的資深工程主管。
下面是使用者回報、已經排好優先的前幾個問題，每個有代號、摘要、類別、幾個人講、為什麼排這裡，以及原始貼文。

請替「每一個」問題提出 2～3 種做法，每種做法填四格：
  - approach（做法）：具體要做什麼，一兩句話。
  - benefit（好處）：做了之後使用者或團隊得到什麼。
  - cost（代價）：寫實際的事，例如要多花幾天、要動到哪些功能或可能影響哪些功能、
    使用者要多等多久才看得到修正、要不要使用者自己做什麼（例如更新 App）、會不會暫時少掉某個功能。
    不要只寫「成本較高」「比較複雜」這種空話。
  - duration（大概多久）：寫一個範圍，例如「1～2 天」「約 2 週」，並寫清楚是「開發」還是「到使用者手上」
    （例如 App 要送審、要等使用者更新）。假設是一位熟悉這塊的工程師在做。

每種做法還要標一個 direction（方向），只能從這幾個選：先止血、根本修好、防止再發生、改產品設計、跟使用者溝通。
同一個問題裡，每種做法的方向必須不一樣，而且內容要真的是不同的路，不可以是同一件事換句話說。
例如「先關掉有問題的功能」和「找出原因修好」是不同的路；「修好 bug」和「修好 bug 並加測試」不算不同。

只根據原文寫得出來的事情推論；原文沒講的原因，要用「可能是」「如果是…」的語氣，不要說成確定的事。
全部用繁體中文。

問題：
"""


def load_json(path):
    if not path.exists():
        sys.exit(f"找不到 {path.relative_to(ROOT)}，請先跑前面的程式（到 classify_feedback.py 為止）。")
    return json.loads(path.read_text(encoding="utf-8"))


def save_json(path, data):
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    os.replace(tmp, path)


def load_bodies():
    bodies = {}
    for path in SOURCE_FILES:
        for item in load_json(path):
            bodies[item["url"]] = item["body"]
    return bodies


def build_prompt(problems, bodies):
    lines = []
    for p in problems:
        posts = []
        for post in p["posts"]:
            body = bodies.get(post["url"], "").strip().replace("\r", "")
            if len(body) > BODY_LIMIT:
                body = body[:BODY_LIMIT] + "…"
            posts.append({"source": post["source"], "title": post["title"], "body": body})
        lines.append(json.dumps({
            "id": p["id"],
            "summary": p["summary"],
            "category": p["category"],
            "people": p["people"],
            "why_ranked_here": p["priority_reason"],
            "posts": posts,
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
    """每個問題剛好一次、2～3 種做法、四格都有填、方向不重複。"""
    got = [p["id"] for p in result["problems"]]
    problems = []
    if sorted(got) != sorted(ids):
        problems.append(f"問題代號對不上：應該是 {sorted(ids)}，拿到 {sorted(got)}")
    for p in result["problems"]:
        approaches = p["approaches"]
        if not 2 <= len(approaches) <= 3:
            problems.append(f"{p['id']} 有 {len(approaches)} 種做法，應該是 2～3 種")
        directions = [a["direction"] for a in approaches]
        if len(set(directions)) != len(directions):
            problems.append(f"{p['id']} 的做法方向重複：{directions}")
        for a in approaches:
            if a["direction"] not in DIRECTIONS:
                problems.append(f"{p['id']} 有不在清單裡的方向：{a['direction']}")
            empty = [k for k in ("approach", "benefit", "cost", "duration") if not a[k].strip()]
            if empty:
                problems.append(f"{p['id']} 有做法沒填：{empty}")
    if problems:
        sys.exit("Claude Code 的建議不符合格式，沒有存檔：\n" + "\n".join(problems))


def write_report(items):
    out = [
        "# 前五名問題的建議做法",
        "",
        "依任務三的優先排序取前五名。每個問題 2～3 種做法，方向都不同。",
        "時間是假設一位熟悉這塊的工程師在做，實際要看團隊狀況。",
        "",
    ]
    for it in items:
        out.append(f"## 第 {it['rank']} 名：{it['summary']}")
        out.append("")
        out.append(f"- 優先：{it['priority']}（{it['category']}，{it['people']} 人講）")
        out.append(f"- 為什麼排這裡：{it['priority_reason']}")
        out.append("- 原文：" + "、".join(f"[{p['title']}]({p['url']})" for p in it["posts"]))
        out.append("")
        for n, a in enumerate(it["approaches"], 1):
            out.append(f"### 做法 {n}（{a['direction']}）")
            out.append("")
            out.append("| | |")
            out.append("|---|---|")
            for label, key in (("做法", "approach"), ("好處", "benefit"), ("代價", "cost"), ("大概多久", "duration")):
                text = a[key].replace("|", "｜").replace("\n", " ")
                out.append(f"| **{label}** | {text} |")
            out.append("")
    REPORT_FILE.write_text("\n".join(out), encoding="utf-8")


def main():
    force = "--force" in sys.argv[1:]
    rows = load_json(CLASSIFIED_FILE)
    top = [r for r in sorted(rows, key=lambda r: r["rank"]) if r["tier"] != 4][:TOP_N]
    if not top:
        sys.exit("任務三的結果裡沒有可以給建議的問題。")
    # 代號直接用名次，Claude Code 在建議裡提到別的問題時，讀的人看得懂。
    for r in top:
        r["id"] = f"第 {r['rank']} 名"
    ids = [r["id"] for r in top]

    prompt = build_prompt(top, load_bodies())
    input_hash = hashlib.sha256(prompt.encode("utf-8")).hexdigest()
    cache = json.loads(CACHE_FILE.read_text(encoding="utf-8")) if CACHE_FILE.exists() else {}
    if not force and cache.get("input_hash") == input_hash:
        result = cache["result"]
        print("輸入跟上次一樣，沿用上次 Claude Code 的結果（要重跑請加 --force）。")
    else:
        print(f"把前 {len(top)} 名一次交給 Claude Code 想做法…")
        result = ask_claude(prompt)
        check_result(result, ids)
        save_json(CACHE_FILE, {"input_hash": input_hash, "result": result})

    answers = {p["id"]: p["approaches"] for p in result["problems"]}
    items = []
    for r in top:
        items.append({
            "rank": r["rank"],
            "summary": r["summary"],
            "priority": r["priority"],
            "category": r["category"],
            "people": r["people"],
            "priority_reason": r["priority_reason"],
            "posts": r["posts"],
            "approaches": answers[r["id"]],
        })

    save_json(OUTPUT_FILE, items)
    write_report(items)
    print(f"{len(items)} 個問題，共 {sum(len(i['approaches']) for i in items)} 種做法")
    print(f"建議在：{REPORT_FILE.relative_to(ROOT)}")


if __name__ == "__main__":
    runlog.run(main)
