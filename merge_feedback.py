"""任務二（下半）：把 GitHub 和論壇的回饋合在一起、去掉重複、濾掉跟產品無關的。

步驟：
1. 同一個人貼兩次：論壇上同一個帳號、標題和內容都一樣（或幾乎一樣）的，留最早那則，
   其他刪掉（不用 AI）。標題只有符號的不判定。
2. 其餘全部一次交給 Claude Code（claude -p），分成：
   - 合併組：同一個問題不同人講的合成一筆（中英文都算），
     拿不定的照樣留著，標「不確定」；
   - 濾掉：跟產品無關的。
3. 存檔：
   data/merged.json        合併後的每一筆
   data/filtered.json      濾掉的
   data/duplicates.json    同一個人重複貼、被刪掉的
   data/merge_report.md    給人看的清單，每一組都寫為什麼

輸入沒變就不再叫 Claude Code，直接用上次的結果（省用量）。加 --force 強制重跑。

用法：python3 merge_feedback.py [--force]
"""

import difflib
import hashlib
import json
import os
import re
import subprocess
import sys
from pathlib import Path
import runlog

ROOT = Path(__file__).resolve().parent
DATA_DIR = ROOT / "data"
GITHUB_FILE = DATA_DIR / "github_items.json"
FORUM_FILE = DATA_DIR / "forum_items.json"
CACHE_FILE = DATA_DIR / "merge_cache.json"
MERGED_FILE = DATA_DIR / "merged.json"
FILTERED_FILE = DATA_DIR / "filtered.json"
DUPLICATES_FILE = DATA_DIR / "duplicates.json"
REPORT_FILE = DATA_DIR / "merge_report.md"

BODY_LIMIT = 600
CLAUDE_TIMEOUT = 900
SOURCE_LABEL = {"issue": "GitHub Issue", "discussion": "GitHub Discussion", "forum": "論壇"}

RESULT_SCHEMA = {
    "type": "object",
    "properties": {
        "groups": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "summary": {"type": "string"},
                    "item_ids": {"type": "array", "items": {"type": "string"}, "minItems": 1},
                    "uncertain": {"type": "boolean"},
                    "reason": {"type": "string"},
                },
                "required": ["summary", "item_ids", "uncertain", "reason"],
            },
        },
        "filtered": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "item_id": {"type": "string"},
                    "reason": {"type": "string"},
                },
                "required": ["item_id", "reason"],
            },
        },
    },
    "required": ["groups", "filtered"],
}

PROMPT = """你在整理「A 任務板」這套任務管理軟體（看板、任務、截止日、通知、手機 App、網頁版）的使用者回饋。
下面是 GitHub 和論壇上的貼文，每一則有 id、來源、標題、內容，論壇的還有帳號。

請把每一則放進「剛好一個」地方：某一個 groups，或 filtered。不可以漏掉，也不可以重複。

一、filtered：跟 A 任務板無關的，例如徵才、廣告、問鍵盤或椅子、問午餐、生活閒聊、
    一般的 Excel 教學問題，還有講「別的軟體」本身的問題（例如另一套聊天軟體斷線）。
    注意：抱怨 A 任務板的價格、拿 A 任務板跟別家比較、稱讚 A 任務板，都算跟產品有關，不要濾掉。
    reason 用一句話寫為什麼無關。

二、groups：其他全部放進 groups，只有一則的也自成一組。
    - 只有講「同一個具體問題」才合在一起：同樣的症狀、同樣的功能需求。
      只是同一個大方向（例如都跟通知有關）但問題不同的，不要合。
      例：「通知信每封寄兩次」「通知太多」「Android 收不到推播」「@ 同事沒通知」是四個不同的問題。
    - 不同語言講同一件事的要合在一起（例如英文的 crash 跟中文的閃退）。
    - summary：一句繁體中文，講清楚這個問題是什麼。
    - reason：多於一則時，寫為什麼這幾則是同一個問題（共同的症狀或需求）；只有一則時寫「只有這一則」。
    - uncertain：拿不定的設成 true，照樣留著，並在 reason 寫清楚拿不定什麼。
      包括：不確定跟產品有沒有關係，或不確定該不該跟別則合併。

貼文：
"""


def load_json(path, default=None):
    if path.exists():
        return json.loads(path.read_text(encoding="utf-8"))
    if default is None:
        sys.exit(f"找不到 {path.relative_to(ROOT)}，請先跑抓資料的程式。")
    return default


def save_json(path, data):
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    os.replace(tmp, path)


def item_id(item):
    """短代號：gh-issue-12、gh-discussion-22、forum-fo08。"""
    tail = item["url"].rstrip("/").rsplit("/", 1)[-1]
    if item["type"] == "forum":
        return "forum-" + item["url"].rsplit("#", 1)[-1]
    return f"gh-{item['type']}-{tail}"


def normalize(text):
    return re.sub(r"[\W_]+", "", text).lower()


SIMILAR_RATIO = 0.9  # 內容相似到這個程度才算同一篇


def same_body(a, b):
    """內容一樣、其中一篇包含另一篇（例如後一篇只多一句「不小心又按了一次」），或幾乎一樣。"""
    a, b = normalize(a), normalize(b)
    if a == b:
        return True
    if not a or not b:
        return False
    shorter, longer = sorted((a, b), key=len)
    if shorter in longer:
        return True
    return difflib.SequenceMatcher(None, a, b).ratio() >= SIMILAR_RATIO


def remove_same_person_duplicates(items):
    """論壇上同一個帳號重複貼的，留最早那則。回傳 (留下的, 刪掉的紀錄)。

    三個條件都要符合才算重複，寧可漏刪也不要誤刪：
    1. 同一個帳號；
    2. 標題整理後一樣，而且不是空的（標題只有符號或表情符號時，整理後是空的，不判定）；
    3. 內容一樣或幾乎一樣（只看標題的話，同一個人用「求救」這種標題問兩件事會被誤刪）。
    """
    kept, removed = [], []
    earlier = {}  # (帳號, 整理後的標題) → 之前留下的貼文
    for item in sorted(items, key=lambda it: it["created_at"]):
        if item["type"] != "forum":
            kept.append(item)
            continue
        title = normalize(item["title"])
        if not title:
            kept.append(item)
            continue
        key = (item["author"], title)
        original = next((o for o in earlier.get(key, []) if same_body(o["body"], item["body"])), None)
        if original:
            removed.append({
                "removed": {"id": item["id"], "title": item["title"], "url": item["url"], "created_at": item["created_at"]},
                "kept": {"id": original["id"], "title": original["title"], "url": original["url"], "created_at": original["created_at"]},
                "reason": f"同一個帳號 {item['author']} 貼了兩次標題和內容都一樣的文，留最早那則",
            })
        else:
            earlier.setdefault(key, []).append(item)
            kept.append(item)
    return kept, removed


def build_prompt(items):
    lines = []
    for item in items:
        body = item["body"].strip().replace("\r", "")
        if len(body) > BODY_LIMIT:
            body = body[:BODY_LIMIT] + "…"
        entry = {"id": item["id"], "source": SOURCE_LABEL[item["type"]], "title": item["title"], "body": body}
        if item["type"] == "forum":
            entry["author"] = item["author"]
        lines.append(json.dumps(entry, ensure_ascii=False))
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
    """每一則都要剛好出現一次。"""
    placed = [i for g in result["groups"] for i in g["item_ids"]] + [f["item_id"] for f in result["filtered"]]
    unknown = sorted(set(placed) - set(ids))
    missing = sorted(set(ids) - set(placed))
    repeated = sorted({i for i in placed if placed.count(i) > 1})
    problems = []
    if unknown:
        problems.append(f"不存在的 id：{unknown}")
    if missing:
        problems.append(f"漏掉的 id：{missing}")
    if repeated:
        problems.append(f"重複出現的 id：{repeated}")
    if problems:
        sys.exit("Claude Code 的分組結果不完整，沒有存檔：\n" + "\n".join(problems))


def people_count(posts):
    """論壇用帳號算，同一個人只算一次；GitHub 沒存發文者，每一則算一個人。"""
    forum_authors = {p["author"] for p in posts if p["type"] == "forum"}
    github_posts = sum(1 for p in posts if p["type"] != "forum")
    return len(forum_authors) + github_posts


def public_post(item):
    return {
        "id": item["id"],
        "source": SOURCE_LABEL[item["type"]],
        "title": item["title"],
        "created_at": item["created_at"],
        "url": item["url"],
    }


def write_report(merged, filtered, duplicates):
    out = ["# 合併與過濾結果", ""]
    multi = [g for g in merged if len(g["posts"]) > 1]
    total_posts = sum(len(g["posts"]) for g in merged)
    out.append(f"- 合併後 {len(merged)} 筆（由 {total_posts} 則貼文合成，其中 {len(multi)} 筆是多則合併）")
    out.append(f"- 標「不確定」的 {sum(1 for g in merged if g['uncertain'])} 筆")
    out.append(f"- 濾掉 {len(filtered)} 則（跟產品無關）")
    out.append(f"- 同一個人重複貼、刪掉 {len(duplicates)} 則")
    out.append("")

    out += ["## 一、合併後的每一筆", "", "依幾個人講排序。", ""]
    for n, g in enumerate(merged, 1):
        tag = "【不確定】" if g["uncertain"] else ""
        out.append(f"### {n}. {tag}{g['summary']}")
        out.append("")
        for p in g["posts"]:
            out.append(f"- {p['source']}：[{p['title']}]({p['url']})")
        out.append("")
        out.append(f"**{g['people']} 個人講**")
        out.append("")
        if len(g["posts"]) > 1 or g["uncertain"]:
            out.append(f"為什麼：{g['reason']}")
            out.append("")

    out += ["## 二、濾掉的（跟產品無關）", ""]
    for f in filtered:
        out.append(f"- [{f['title']}]({f['url']})：{f['reason']}")
    out.append("")

    out += ["## 三、同一個人重複貼、刪掉的", ""]
    for d in duplicates:
        r, k = d["removed"], d["kept"]
        out.append(f"- 刪掉 [{r['title']}]({r['url']})（{r['created_at']}），留下 [{k['title']}]({k['url']})（{k['created_at']}）：{d['reason']}")
    out.append("")
    REPORT_FILE.write_text("\n".join(out), encoding="utf-8")


def main():
    force = "--force" in sys.argv[1:]
    items = load_json(GITHUB_FILE) + load_json(FORUM_FILE)
    for item in items:
        item["id"] = item_id(item)
    by_id = {it["id"]: it for it in items}
    if len(by_id) != len(items):
        sys.exit("有兩則貼文的代號一樣，請檢查資料。")

    kept, duplicates = remove_same_person_duplicates(items)
    kept_ids = [it["id"] for it in kept]
    prompt = build_prompt(kept)
    input_hash = hashlib.sha256(prompt.encode("utf-8")).hexdigest()

    cache = load_json(CACHE_FILE, {})
    if not force and cache.get("input_hash") == input_hash:
        result = cache["result"]
        print("輸入跟上次一樣，沿用上次 Claude Code 的結果（要重跑請加 --force）。")
    else:
        print(f"把 {len(kept)} 則一次交給 Claude Code 分組…")
        result = ask_claude(prompt)
        check_result(result, kept_ids)
        save_json(CACHE_FILE, {"input_hash": input_hash, "result": result})

    merged = []
    for g in result["groups"]:
        posts = sorted((by_id[i] for i in g["item_ids"]), key=lambda it: it["created_at"])
        merged.append({
            "summary": g["summary"],
            "uncertain": g["uncertain"],
            "reason": g["reason"],
            "people": people_count(posts),
            "posts": [public_post(p) for p in posts],
        })
    merged.sort(key=lambda g: (-g["people"], g["summary"]))

    filtered = []
    for f in result["filtered"]:
        item = by_id[f["item_id"]]
        filtered.append({**public_post(item), "reason": f["reason"]})

    save_json(MERGED_FILE, merged)
    save_json(FILTERED_FILE, filtered)
    save_json(DUPLICATES_FILE, duplicates)
    write_report(merged, filtered, duplicates)

    print(f"全部 {len(items)} 則：同一人重複刪掉 {len(duplicates)} 則，濾掉 {len(filtered)} 則，"
          f"其餘 {sum(len(g['posts']) for g in merged)} 則合成 {len(merged)} 筆"
          f"（不確定 {sum(1 for g in merged if g['uncertain'])} 筆）")
    print(f"清單在：{REPORT_FILE.relative_to(ROOT)}")


if __name__ == "__main__":
    runlog.run(main)
