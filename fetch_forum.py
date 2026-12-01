"""任務二（上半）：抓論壇貼文，只抓新的。

論壇的資料格式跟 Reddit 一樣（Listing → children → t3）。
每一筆整理成跟 GitHub 一樣的格式：type、title、body、created_at、url，
另外多留 author：只用來找「同一個人貼兩次」，報告上不顯示。
每抓一頁停 1～2 秒。

用法：python3 fetch_forum.py
"""

import json
import os
import random
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timezone
from pathlib import Path
import runlog

LISTING_URL = "https://ainewseveryday123.github.io/a-board-demo/r/aboard/new.json"
# 貼文的 url 欄位是相對網址（例如 index.html#fo08），要接在論壇首頁後面才連得到。
SITE_URL = "https://ainewseveryday123.github.io/a-board-demo/"

ROOT = Path(__file__).resolve().parent
DATA_DIR = ROOT / "data"
ITEMS_FILE = DATA_DIR / "forum_items.json"
STATE_FILE = DATA_DIR / "forum_state.json"

PAGE_LIMIT = 100
MAX_PAGES = 50  # 保險：避免分頁參數壞掉時一直抓下去


def get_page(after):
    params = {"limit": PAGE_LIMIT}
    if after:
        params["after"] = after
    url = f"{LISTING_URL}?{urllib.parse.urlencode(params)}"
    req = urllib.request.Request(url, headers={"User-Agent": "a-board-tracker"})
    try:
        with urllib.request.urlopen(req, timeout=30) as resp:
            payload = json.load(resp)
    except urllib.error.HTTPError as e:
        sys.exit(f"論壇回應錯誤：HTTP {e.code}")
    except urllib.error.URLError as e:
        sys.exit(f"連不上論壇：{e.reason}")
    except json.JSONDecodeError:
        sys.exit("論壇回傳的不是 JSON。")
    if payload.get("kind") != "Listing":
        sys.exit("論壇回傳的格式不是 Reddit 的 Listing。")
    return payload["data"]


def to_item(post):
    created = datetime.fromtimestamp(post["created_utc"], timezone.utc)
    return {
        "type": "forum",
        "title": post["title"],
        "body": post.get("selftext", ""),
        "created_at": created.strftime("%Y-%m-%dT%H:%M:%SZ"),
        "url": urllib.parse.urljoin(SITE_URL, post["url"]),
        "author": post["author"],
    }


def fetch_new(seen_urls):
    """由新到舊抓，碰到抓過的就停。"""
    new_items = []
    after = None
    seen_afters = set()
    for page_no in range(MAX_PAGES):
        if page_no > 0:
            time.sleep(random.uniform(1, 2))
        data = get_page(after)
        posts = [c for c in data["children"] if c.get("kind") == "t3"]
        if page_no == 0 and not posts:
            # 「沒有新的」是正常的（會碰到抓過的就停），但第一頁整頁 0 篇代表網站改版、
            # 資料被清空或網址錯了。當成成功的話，報告會悄悄少掉整個論壇。
            sys.exit("論壇回傳 0 篇貼文，可能是網站改版、資料被清空或網址錯了。這次不存檔，請檢查論壇。")
        hit_seen = False
        for child in data["children"]:
            if child.get("kind") != "t3":
                continue
            item = to_item(child["data"])
            if item["url"] in seen_urls:
                hit_seen = True
                break
            new_items.append(item)
        after = data.get("after")
        if hit_seen or not after or after in seen_afters:
            return new_items
        seen_afters.add(after)
    sys.exit(f"抓了 {MAX_PAGES} 頁還沒抓完，先停下來，請檢查分頁。")


def load_json(path, default):
    if path.exists():
        return json.loads(path.read_text(encoding="utf-8"))
    return default


def save_json(path, data):
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    os.replace(tmp, path)


def main():
    DATA_DIR.mkdir(exist_ok=True)
    items = load_json(ITEMS_FILE, [])
    state = load_json(STATE_FILE, {"seen_urls": []})
    seen_urls = set(state["seen_urls"])

    new_items = fetch_new(seen_urls)

    items.extend(new_items)
    items.sort(key=lambda it: it["created_at"], reverse=True)
    seen_urls.update(it["url"] for it in new_items)
    save_json(ITEMS_FILE, items)
    save_json(STATE_FILE, {
        "seen_urls": sorted(seen_urls),
        "last_run": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "last_new": len(new_items),  # 這次新抓幾則，報告最上面會顯示
    })
    print(f"論壇：這次新抓 {len(new_items)} 筆，累計 {len(items)} 筆")
    print(f"存在：{ITEMS_FILE.relative_to(ROOT)}")


if __name__ == "__main__":
    runlog.run(main)
