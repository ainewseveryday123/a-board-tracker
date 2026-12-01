"""任務一：抓 GitHub repo 的 Issues 和 Discussions，只抓新的。

每一筆只留：type（issue / discussion）、title、body、created_at、url。
只讀不寫：只送 GraphQL 查詢，不送任何會改 GitHub 的請求。

用法：python3 fetch_github.py
"""

import json
import os
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path
import runlog

OWNER = "ainewseveryday123"
REPO = "a-board-demo"

ROOT = Path(__file__).resolve().parent
ENV_FILE = ROOT / ".env"
DATA_DIR = ROOT / "data"
ITEMS_FILE = DATA_DIR / "github_items.json"
STATE_FILE = DATA_DIR / "github_state.json"

API_URL = "https://api.github.com/graphql"
PAGE_SIZE = 50
PAUSE_SECONDS = 0.5

# 兩種都照發文時間由新到舊排，碰到抓過的就可以停。
QUERIES = {
    "issue": """
query($owner: String!, $name: String!, $first: Int!, $after: String) {
  repository(owner: $owner, name: $name) {
    items: issues(first: $first, after: $after, states: [OPEN, CLOSED],
                  orderBy: {field: CREATED_AT, direction: DESC}) {
      totalCount
      pageInfo { hasNextPage endCursor }
      nodes { title body createdAt url }
    }
  }
}""",
    "discussion": """
query($owner: String!, $name: String!, $first: Int!, $after: String) {
  repository(owner: $owner, name: $name) {
    items: discussions(first: $first, after: $after,
                       orderBy: {field: CREATED_AT, direction: DESC}) {
      totalCount
      pageInfo { hasNextPage endCursor }
      nodes { title body createdAt url }
    }
  }
}""",
}


def read_token():
    """從 .env 讀 GITHUB_TOKEN。只回傳值，不印出來。"""
    if not ENV_FILE.exists():
        sys.exit("找不到 .env，請先建立並填入 GITHUB_TOKEN。")
    for line in ENV_FILE.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if line.startswith("GITHUB_TOKEN="):
            token = line.split("=", 1)[1].strip().strip('"').strip("'")
            if token:
                return token
    sys.exit(".env 裡的 GITHUB_TOKEN 是空的，請在等號後面貼上 token。")


def graphql(token, query, variables):
    body = json.dumps({"query": query, "variables": variables}).encode("utf-8")
    req = urllib.request.Request(
        API_URL,
        data=body,
        headers={
            "Authorization": f"bearer {token}",
            "Content-Type": "application/json",
            "User-Agent": "a-board-tracker",
        },
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=30) as resp:
            payload = json.load(resp)
    except urllib.error.HTTPError as e:
        if e.code == 401:
            sys.exit("GitHub 回應 401：token 無效或過期，請檢查 .env 裡的 GITHUB_TOKEN。")
        sys.exit(f"GitHub 回應錯誤：HTTP {e.code}")
    except urllib.error.URLError as e:
        sys.exit(f"連不上 GitHub：{e.reason}")
    if payload.get("errors"):
        messages = "; ".join(err.get("message", "") for err in payload["errors"])
        sys.exit(f"GitHub 查詢錯誤：{messages}")
    repo = payload["data"]["repository"]
    if repo is None:
        sys.exit(f"找不到 repo {OWNER}/{REPO}，或 token 沒有權限讀取。")
    return repo["items"]


def fetch_new(token, kind, seen_urls):
    """由新到舊抓，碰到抓過的就停。回傳 (新的項目, GitHub 上的總數)。"""
    new_items = []
    cursor = None
    total = None
    while True:
        page = graphql(token, QUERIES[kind], {
            "owner": OWNER, "name": REPO, "first": PAGE_SIZE, "after": cursor,
        })
        total = page["totalCount"]
        hit_seen = False
        for node in page["nodes"]:
            if node["url"] in seen_urls:
                hit_seen = True
                break
            new_items.append({
                "type": kind,
                "title": node["title"],
                "body": node["body"],
                "created_at": node["createdAt"],
                "url": node["url"],
            })
        if hit_seen or not page["pageInfo"]["hasNextPage"]:
            return new_items, total
        cursor = page["pageInfo"]["endCursor"]
        time.sleep(PAUSE_SECONDS)


def load_json(path, default):
    if path.exists():
        return json.loads(path.read_text(encoding="utf-8"))
    return default


def save_json(path, data):
    """先寫暫存檔再換名，中途失敗不會留下寫一半的檔案。"""
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    os.replace(tmp, path)


def main():
    token = read_token()
    DATA_DIR.mkdir(exist_ok=True)

    items = load_json(ITEMS_FILE, [])
    state = load_json(STATE_FILE, {"seen_urls": []})
    seen_urls = set(state["seen_urls"])

    results = {}
    for kind in ("issue", "discussion"):
        results[kind] = fetch_new(token, kind, seen_urls)

    # 兩種都抓完才存檔：中途出錯就什麼都不存，下次重跑不會漏。
    all_new = results["issue"][0] + results["discussion"][0]
    items.extend(all_new)
    items.sort(key=lambda it: it["created_at"], reverse=True)
    seen_urls.update(it["url"] for it in all_new)
    save_json(ITEMS_FILE, items)
    save_json(STATE_FILE, {
        "seen_urls": sorted(seen_urls),
        "last_run": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "last_new": len(all_new),  # 這次新抓幾則，報告最上面會顯示
    })

    print(f"repo：{OWNER}/{REPO}")
    for kind, label in (("issue", "Issues"), ("discussion", "Discussions")):
        new_items, total = results[kind]
        stored = sum(1 for it in items if it["type"] == kind)
        print(f"{label}：這次新抓 {len(new_items)} 筆，累計 {stored} 筆，GitHub 上共 {total} 筆")
    print(f"存在：{ITEMS_FILE.relative_to(ROOT)}")


if __name__ == "__main__":
    runlog.run(main)
