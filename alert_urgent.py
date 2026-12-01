"""緊急通知：一小時內，同一個 bug 有三個人以上講，就寄一封信。

規則：
- 只看「故障」這一類（category 是 bug，資料外洩也算）。
- 「同一個 bug」用合併好的那一筆（data/classified.json 的一筆）。
- 人數算法跟報告一樣：論壇同一個帳號只算一次；GitHub 沒抓發文者，一則算一個人。
- 「一小時內」看發文時間：同一筆裡，只要有任何 60 分鐘內出現 3 個不同的人，就寄。
  （不是「這次往回看 60 分鐘」，那樣跨兩次排程的會漏掉。）
- 寄過的不再寄。合併每次可能重新分組，所以只要那一筆裡有任何一則貼文
  是以前觸發寄信的，就當成同一個 bug。
- 第一次跑（還沒有 data/alert_state.json）只記下現有的貼文，不寄。之後只看新貼文。

寄件和收件用 .env 的 SMTP_HOST、SMTP_PORT、MAIL_USER、MAIL_APP_PASSWORD、MAIL_TO。
不會印出 .env 的內容；錯誤訊息裡如果出現密碼會先遮掉。

用法：
  python3 alert_urgent.py              檢查並寄信
  python3 alert_urgent.py --dry-run    只印出會寄什麼，不寄、不記錄
  python3 alert_urgent.py --test-mail  寄一封測試信，確認信箱設定
"""

import json
import os
import smtplib
import ssl
import sys
from datetime import datetime, timedelta, timezone
from email.message import EmailMessage
from pathlib import Path
import runlog

ROOT = Path(__file__).resolve().parent
ENV_FILE = ROOT / ".env"
DATA_DIR = ROOT / "data"
CLASSIFIED_FILE = DATA_DIR / "classified.json"
FORUM_FILE = DATA_DIR / "forum_items.json"
STATE_FILE = DATA_DIR / "alert_state.json"

REPORT_URL = "https://ainewseveryday123.github.io/a-board-tracker/"
MIN_PEOPLE = 3
WINDOW = timedelta(minutes=60)
LOCAL_TZ = timezone(timedelta(hours=8))  # 台北時間
SOURCE_LABEL = {"GitHub Issue": "GitHub", "GitHub Discussion": "GitHub 討論區", "論壇": "論壇"}
MAIL_KEYS = ["SMTP_HOST", "SMTP_PORT", "MAIL_USER", "MAIL_APP_PASSWORD", "MAIL_TO"]


def load_json(path, default=None):
    if path.exists():
        return json.loads(path.read_text(encoding="utf-8"))
    if default is None:
        sys.exit(f"找不到 {path.relative_to(ROOT)}，請先跑到 classify_feedback.py 為止。")
    return default


def save_json(path, data):
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    os.replace(tmp, path)


def parse_time(s):
    return datetime.strptime(s, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc)


def read_mail_settings():
    """從 .env 讀寄信設定。只回傳值，不印出來。"""
    if not ENV_FILE.exists():
        sys.exit("找不到 .env，沒辦法寄信。")
    values = {}
    for line in ENV_FILE.read_text(encoding="utf-8").splitlines():
        key, sep, value = line.strip().partition("=")
        if sep and key in MAIL_KEYS:
            values[key] = value.strip().strip('"').strip("'")
    missing = [k for k in MAIL_KEYS if not values.get(k)]
    if missing:
        sys.exit(f".env 裡少了寄信設定（或是空的）：{'、'.join(missing)}")
    if not values["SMTP_PORT"].isdigit():
        sys.exit(".env 的 SMTP_PORT 應該是數字。")
    return values


def send_mails(settings, mails):
    """用同一個連線寄出全部的信。失敗時把密碼從錯誤訊息裡遮掉。"""
    host, port = settings["SMTP_HOST"], int(settings["SMTP_PORT"])
    password = settings["MAIL_APP_PASSWORD"]
    try:
        context = ssl.create_default_context()
        if port == 465:
            server = smtplib.SMTP_SSL(host, port, timeout=30, context=context)
        else:
            server = smtplib.SMTP(host, port, timeout=30)
            server.starttls(context=context)
        with server:
            server.login(settings["MAIL_USER"], password)
            for subject, body in mails:
                msg = EmailMessage()
                msg["Subject"] = subject
                msg["From"] = settings["MAIL_USER"]
                msg["To"] = settings["MAIL_TO"]
                msg.set_content(body)
                server.send_message(msg)
    except smtplib.SMTPAuthenticationError:
        sys.exit("寄信失敗：信箱或應用程式密碼不對（Gmail 要用「應用程式密碼」，不是登入密碼）。")
    except (smtplib.SMTPException, OSError) as e:
        sys.exit(f"寄信失敗：{type(e).__name__} {str(e).replace(password, '［已遮蔽］')[:300]}")


def person_of(post, authors):
    """跟報告算人數的方式一樣：論壇用帳號，GitHub 一則算一個人。"""
    if post["source"] == "論壇" and authors.get(post["url"]):
        return "forum:" + authors[post["url"]]
    return "post:" + post["url"]


def find_burst(posts, authors):
    """找任何 60 分鐘內有 3 個以上不同的人的一段。回傳那一段的貼文，沒有就回傳 None。"""
    posts = sorted(posts, key=lambda p: p["created_at"])
    best = None
    for i, first in enumerate(posts):
        start = parse_time(first["created_at"])
        window = [p for p in posts[i:] if parse_time(p["created_at"]) - start <= WINDOW]
        people = {person_of(p, authors) for p in window}
        if len(people) >= MIN_PEOPLE and (best is None or len(people) > best[0]):
            best = (len(people), window)
    return best


def fmt_time(s):
    return parse_time(s).astimezone(LOCAL_TZ).strftime("%m/%d %H:%M")


def build_mail(row, people, window):
    subject = f"【緊急】{row['summary']}（1 小時內 {people} 人回報）"
    lines = [
        f"一小時內有 {people} 個人回報同一個故障：",
        "",
        row["summary"],
        "",
        f"這一筆目前共 {row['people']} 人講，以下是這一個小時內的貼文：",
    ]
    for p in window:
        lines.append(f"- {p['title']}（{SOURCE_LABEL.get(p['source'], p['source'])}・{fmt_time(p['created_at'])}）")
        lines.append(f"  {p['url']}")
    others = [p for p in row["posts"] if p not in window]
    if others:
        lines += ["", "同一筆裡更早的貼文："]
        for p in sorted(others, key=lambda p: p["created_at"], reverse=True):
            lines.append(f"- {p['title']}（{SOURCE_LABEL.get(p['source'], p['source'])}・{fmt_time(p['created_at'])}）")
            lines.append(f"  {p['url']}")
    lines += ["", f"完整報告：{REPORT_URL}", "", "（這封信由 a-board-tracker 每小時的排程自動寄出，同一個故障只寄一次。）"]
    return subject, "\n".join(lines)


def main():
    args = sys.argv[1:]
    if "--test-mail" in args:
        settings = read_mail_settings()
        send_mails(settings, [("【測試】a-board-tracker 緊急通知",
                               f"這是測試信。收到代表寄信設定沒問題。\n\n報告：{REPORT_URL}")])
        print("測試信寄出了，請到收件匣確認。")
        return
    dry_run = "--dry-run" in args

    rows = load_json(CLASSIFIED_FILE)
    authors = {it["url"]: it.get("author", "") for it in load_json(FORUM_FILE, [])}
    all_urls = sorted({p["url"] for r in rows for p in r["posts"]})
    now = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")

    if not STATE_FILE.exists():
        if dry_run:
            print(f"第一次跑：會記下現有的 {len(all_urls)} 則貼文，不寄信（--dry-run 不記）。")
            return
        save_json(STATE_FILE, {"enabled_at": now, "baseline_urls": all_urls, "sent": []})
        print(f"第一次跑：記下現有的 {len(all_urls)} 則貼文，這些不會觸發通知。之後只看新貼文。")
        return

    state = load_json(STATE_FILE)
    baseline = set(state["baseline_urls"])
    sent_urls = {u for s in state["sent"] for u in s["urls"]}

    to_send = []
    for r in rows:
        if r["category"] != "bug":
            continue
        if any(p["url"] in sent_urls for p in r["posts"]):
            continue  # 寄過了
        new_posts = [p for p in r["posts"] if p["url"] not in baseline]
        burst = find_burst(new_posts, authors)
        if burst:
            people, window = burst
            to_send.append((r, people, window))

    if not to_send:
        print("沒有要寄的緊急通知。")
        return

    mails = [build_mail(r, people, window) for r, people, window in to_send]
    if dry_run:
        for subject, body in mails:
            print(f"── 會寄：{subject}\n{body}\n")
        print(f"（--dry-run：{len(mails)} 封都沒寄，也沒記錄）")
        return

    send_mails(read_mail_settings(), mails)
    # 寄成功才記，失敗的話下次會再試。
    for (r, people, window), (subject, _) in zip(to_send, mails):
        state["sent"].append({"sent_at": now, "subject": subject, "people": people,
                              "urls": [p["url"] for p in r["posts"]]})
    save_json(STATE_FILE, state)
    print(f"寄出 {len(mails)} 封緊急通知：" + "／".join(s for s, _ in mails))


if __name__ == "__main__":
    runlog.run(main)
