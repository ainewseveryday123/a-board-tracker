"""小檢查：報告超過兩小時（可以用 --max-minutes 改）沒更新就寄信。排程每 30 分鐘叫一次（跟每小時的排程分開）。

- 「報告的更新時間」看 data/report.html 最後一次寫入的時間（build_report.py 成功才會寫）。
- 同一段過期只寄一封；報告更新後，下次再過期才會再寄。狀態記在 data/stale_state.json。
- 這兩種情況先不判斷，等下一次：
  · 每小時的排程正在跑（可能馬上就更新了）。
  · 電腦剛開機或剛從睡眠醒來不到 15 分鐘（排程醒來後會補跑，給它時間）。

用法：python3 check_stale.py [--max-minutes 分鐘]   （預設 120 分鐘；測試時可以改小）
"""

import json
import os
import re
import subprocess
import sys
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path
import mailer
import runlog

ROOT = Path(__file__).resolve().parent
DATA_DIR = ROOT / "data"
REPORT_FILE = DATA_DIR / "report.html"
STATE_FILE = DATA_DIR / "stale_state.json"
RUN_LOG = ROOT / "logs" / "run.log"
DEFAULT_MAX_MINUTES = 120
WAKE_GRACE = timedelta(minutes=15)
MAIN_JOB = "com.aicourse.a-board-tracker.hourly"
LOCAL_TZ = timezone(timedelta(hours=8))


def fmt(ts):
    return datetime.fromtimestamp(ts, LOCAL_TZ).strftime("%Y-%m-%d %H:%M")


def main_job_status():
    """回傳 (有沒有設排程, 正在跑嗎)。"""
    proc = subprocess.run(["/bin/launchctl", "print", f"gui/{os.getuid()}/{MAIN_JOB}"],
                          capture_output=True, text=True)
    if proc.returncode != 0:
        return False, False
    return True, bool(re.search(r"^\s*state = running", proc.stdout, re.M))


def seconds_since_wake():
    """距離開機或從睡眠醒來過了幾秒，取比較近的那一個。查不到回傳 None。"""
    latest = 0
    for key in ("kern.waketime", "kern.boottime"):
        try:
            # 排程的 PATH 很短，用完整路徑；真的找不到就當成查不到，不要當掉。
            out = subprocess.run(["/usr/sbin/sysctl", "-n", key], capture_output=True, text=True).stdout
        except OSError:
            continue
        m = re.search(r"sec = (\d+)", out)
        if m:
            latest = max(latest, int(m.group(1)))
    return time.time() - latest if latest else None


def load_state():
    try:
        return json.loads(STATE_FILE.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {}


def save_state(state):
    tmp = STATE_FILE.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(state, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    os.replace(tmp, STATE_FILE)


def max_age():
    args = sys.argv[1:]
    if "--max-minutes" in args:
        value = args[args.index("--max-minutes") + 1] if args.index("--max-minutes") + 1 < len(args) else ""
        if not value.isdigit() or int(value) < 1:
            raise SystemExit("--max-minutes 後面要接 1 以上的整數")
        return timedelta(minutes=int(value))
    return timedelta(minutes=DEFAULT_MAX_MINUTES)


def fmt_age(age):
    minutes = int(age.total_seconds() // 60)
    return f"{minutes / 60:.1f} 小時" if minutes >= 120 else f"{minutes} 分鐘"


def main():
    limit = max_age()
    if not REPORT_FILE.exists():
        print("還沒有報告，不檢查。")
        return
    updated = REPORT_FILE.stat().st_mtime
    age = timedelta(seconds=time.time() - updated)
    state = load_state()

    if age <= limit:
        if state:
            save_state({})  # 報告更新了，下次再過期可以再寄
        print(f"報告 {fmt(updated)} 更新，{int(age.total_seconds() // 60)} 分鐘前，正常。")
        return

    if state.get("alerted_for") == updated:
        print(f"報告從 {fmt(updated)} 就沒更新，已經寄過信，不重寄。")
        return

    installed, running = main_job_status()
    if running:
        print("報告過期，但每小時的排程正在跑，等下一次再看。")
        return
    since_wake = seconds_since_wake()
    if since_wake is not None and since_wake < WAKE_GRACE.total_seconds():
        print("報告過期，但電腦剛醒來，排程會補跑，等下一次再看。")
        return

    last_run = RUN_LOG.read_text(encoding="utf-8").splitlines()[-1] if RUN_LOG.exists() else "（沒有紀錄）"
    body = "\n".join([
        f"報告最後一次更新是 {fmt(updated)}（台北時間），已經 {fmt_age(age)}沒更新了"
        f"（超過 {fmt_age(limit)}就會通知）。",
        "",
        f"每小時的排程：{'有設定' if installed else '沒有設定（可能被移除了）'}",
        f"最近一次執行紀錄（logs/run.log）：\n  {last_run}",
        "",
        "可能的原因：排程被停掉、電腦一直在睡眠、或排程每次都失敗（失敗的話應該另外收過「排程失敗」的信）。",
        "可以在專案裡跑 ./schedule.sh status 看排程狀態。",
        "",
        "同一段時間只寄這一封，報告更新後才會重新開始計算。",
        f"報告：{mailer.REPORT_URL}",
    ])
    subject = f"【報告過期】a-board-tracker 報告已經 {fmt_age(age)}沒更新"
    try:
        mailer.send([(subject, body)])
    except mailer.MailError as e:
        raise SystemExit(f"報告過期，但通知寄不出去：{e}")
    save_state({"alerted_for": updated, "sent_at": fmt(time.time())})
    print(f"寄出：{subject}")


if __name__ == "__main__":
    runlog.run(main)
