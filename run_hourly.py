"""每小時跑一次的總流程（排程叫的就是這支）。

順序：抓 GitHub → 抓論壇 → 合併 → 分類 → 緊急通知 → 建議做法 → 產生報告 → 推上網
- 任何一步失敗就停在那裡，後面都不跑。每一步自己會在 data/run.log 留一行紀錄。
- 緊急通知排在分類後面、建議做法前面：通知不用等後面比較慢的步驟，後面失敗也不影響寄信。
- 沒有新貼文時，每一步都沿用上次 Claude Code 的結果，不會重叫。
- 報告「有變」才推上 GitHub。比的時候不算最上面「最後更新」那一條，不然每小時都會變。
  推的時候只會存 docs/index.html 一個檔案；如果本機有別的還沒推的版本，就不推，當成失敗。

每次跑完：
- 在 logs/run.log 寫一行：時間、成功或失敗、抓到幾則、新的幾則、有沒有寄緊急通知。只留最近 30 天。
- 失敗就寄信，標題寫失敗在哪一步，內文附錯誤訊息。連續失敗只寄第一封；
  恢復正常時再寄一封「好了」。狀態記在 data/schedule_state.json。

用法：python3 run_hourly.py
"""

import json
import os
import re
import shutil
import subprocess
import sys
import traceback
from collections import deque
from datetime import datetime, timedelta, timezone
from pathlib import Path
import mailer
import runlog

ROOT = Path(__file__).resolve().parent
DATA_DIR = ROOT / "data"
REPORT_FILE = DATA_DIR / "report.html"
PUBLISHED_FILE = ROOT / "docs" / "index.html"
PUBLISHED_PATH = "docs/index.html"
ALERT_STATE = DATA_DIR / "alert_state.json"
SCHEDULE_STATE = DATA_DIR / "schedule_state.json"
RUN_LOG = ROOT / "logs" / "run.log"
KEEP_DAYS = 30
LOCAL_TZ = timezone(timedelta(hours=8))
TIME_FMT = "%Y-%m-%d %H:%M:%S"
ERROR_LINES = 40  # 失敗信裡附上那一步最後幾行輸出

# (程式, 信和紀錄上的名字)
STEPS = [
    ("fetch_github.py", "抓 GitHub"),
    ("fetch_forum.py", "抓論壇"),
    ("merge_feedback.py", "合併"),
    ("classify_feedback.py", "分類"),
    ("alert_urgent.py", "緊急通知"),
    ("suggest_fixes.py", "建議做法"),
    ("build_report.py", "產生報告"),
]
PUBLISH_STEP = "推上網"


class StepFailed(Exception):
    def __init__(self, step, output):
        super().__init__(step)
        self.step = step
        self.output = output


def now_local():
    return datetime.now(LOCAL_TZ)


def load_json(path, default):
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return default


def save_json(path, data):
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    os.replace(tmp, path)


# ── 跑每一步 ─────────────────────────────────────────────

def run_step(script, name):
    """跑一支程式，輸出照樣印出來（進 data/schedule.log），同時留最後幾行給失敗信用。"""
    print(f"[{now_local().strftime(TIME_FMT)}] ▶ {script}", flush=True)
    tail = deque(maxlen=ERROR_LINES)
    proc = subprocess.Popen([sys.executable, str(ROOT / script)], cwd=ROOT, text=True,
                            stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                            env={**os.environ, "PYTHONUNBUFFERED": "1"})
    for line in proc.stdout:
        print(line, end="", flush=True)
        tail.append(line.rstrip("\n"))
    proc.wait()
    if proc.returncode != 0:
        tail.append(f"（{script} 結束代碼 {proc.returncode}，後面的步驟都沒跑）")
        raise StepFailed(name, "\n".join(tail))


def git(*args):
    proc = subprocess.run(["git", *args], cwd=ROOT, capture_output=True, text=True)
    if proc.returncode != 0:
        raise StepFailed(PUBLISH_STEP, f"git {' '.join(args[:2])} 失敗：{proc.stderr.strip()[:500]}")
    return proc.stdout.strip()


def without_update_line(text):
    return re.sub(r'<div class="updated">.*?</div>', "", text, count=1, flags=re.S)


def publish():
    new = REPORT_FILE.read_text(encoding="utf-8")
    old = PUBLISHED_FILE.read_text(encoding="utf-8") if PUBLISHED_FILE.exists() else ""
    if without_update_line(new) != without_update_line(old):
        shutil.copyfile(REPORT_FILE, PUBLISHED_FILE)
        # 指定路徑的 commit：只存這一個檔案，就算暫存區裡有別的東西也不會帶進去。
        git("commit", "-q", "-m", f"自動更新報告 {now_local().strftime('%Y-%m-%d %H:%M')}", "--", PUBLISHED_PATH)
        print("報告內容有變，存了一個版本。", flush=True)
    else:
        print("報告內容沒變，不推。", flush=True)

    if git("rev-parse", "--abbrev-ref", "HEAD") != "main":
        raise StepFailed(PUBLISH_STEP, "目前不在 main 分支，不推。")
    ahead = git("rev-list", "origin/main..HEAD").split()
    if not ahead:
        return
    # 只推排程自己存的版本（只改 docs/index.html）。有人手動存了別的版本，就不要替他推。
    for sha in ahead:
        files = git("diff-tree", "--no-commit-id", "--name-only", "-r", sha).split("\n")
        if files != [PUBLISHED_PATH]:
            raise StepFailed(PUBLISH_STEP, f"本機有還沒推的版本 {sha[:7]} 改了別的檔案，排程不替你推。請手動確認後再推。")
    git("push", "-q", "origin", "main")
    print(f"推上 GitHub 了（{len(ahead)} 個版本）。", flush=True)


# ── logs/run.log ─────────────────────────────────────────

def fetch_counts(done):
    """抓到幾則（目前存著的總數）、新的幾則（這一輪新抓的）。沒跑到的寫「—」。"""
    parts, total, new = [], 0, 0
    for script, label, items_file, state_file in [
        ("fetch_github.py", "GitHub", "github_items.json", "github_state.json"),
        ("fetch_forum.py", "論壇", "forum_items.json", "forum_state.json"),
    ]:
        if script not in done:
            return "抓到 —", "新的 —"
        total += len(load_json(DATA_DIR / items_file, []))
        n = load_json(DATA_DIR / state_file, {}).get("last_new", 0)
        new += n
        parts.append(f"{label} {n}")
    return f"抓到 {total} 則", f"新的 {new} 則（{'、'.join(parts)}）"


def write_run_log(started, ok, done, alerts_sent, failure, mail_note):
    fetched, new = fetch_counts(done)
    if "alert_urgent.py" not in done:
        alert = "緊急通知：沒跑到"
    else:
        alert = f"緊急通知：寄出 {alerts_sent} 封" if alerts_sent else "緊急通知：沒有"
    cols = [started.strftime(TIME_FMT), "成功" if ok else "失敗", fetched, new, alert]
    if failure:
        reason = next((l for l in reversed(failure.output.splitlines()) if l.strip() and not l.startswith("（")),
                      failure.output.strip()[:100])
        cols.append(f"失敗在「{failure.step}」：{runlog.redact(reason)[:200]}")
    if mail_note:
        cols.append(mail_note)
    line = "  ".join(cols)

    RUN_LOG.parent.mkdir(exist_ok=True)
    cutoff = (started - timedelta(days=KEEP_DAYS)).strftime(TIME_FMT)
    old = RUN_LOG.read_text(encoding="utf-8").splitlines() if RUN_LOG.exists() else []
    # 每一行開頭是時間，字串比較就是時間先後。只留最近 30 天。
    kept = [l for l in old if l[:19] >= cutoff]
    tmp = RUN_LOG.with_suffix(".log.tmp")
    tmp.write_text("\n".join(kept + [line]) + "\n", encoding="utf-8")
    os.replace(tmp, RUN_LOG)


# ── 失敗／恢復通知 ───────────────────────────────────────

def notify(started, failure):
    """連續失敗只寄第一封；恢復時寄一封。回傳要寫進紀錄的備註（寄不出去時）。"""
    state = load_json(SCHEDULE_STATE, {"failing": False, "notified": False})
    when = started.strftime("%Y-%m-%d %H:%M")
    mail = None

    if failure:
        if not state.get("failing"):
            state = {"failing": True, "notified": False, "since": when, "step": failure.step, "count": 0}
        state["count"] = state.get("count", 0) + 1
        state["last_step"] = failure.step
        if not state["notified"]:
            mail = (f"【排程失敗】a-board-tracker 失敗在「{failure.step}」這一步",
                    "\n".join([
                        f"每小時的排程在 {when}（台北時間）失敗了。",
                        f"失敗在：{failure.step}，後面的步驟都沒跑，報告這一輪沒有更新。",
                        "",
                        "錯誤訊息（那一步最後幾行輸出）：",
                        "----------------------------------------",
                        runlog.redact(failure.output),
                        "----------------------------------------",
                        "",
                        "接下來如果一直失敗，不會每小時再寄；恢復正常時會再寄一封通知。",
                        "完整紀錄：專案裡的 logs/run.log、data/run.log、data/schedule.log",
                        f"報告：{mailer.REPORT_URL}",
                    ]))
    elif state.get("failing"):
        if state.get("notified"):
            mail = ("【排程恢復】a-board-tracker 恢復正常了",
                    "\n".join([
                        f"每小時的排程在 {when}（台北時間）跑成功了，恢復正常。",
                        f"從 {state.get('since')} 開始失敗，連續失敗 {state.get('count', 1)} 次，"
                        f"第一次失敗在「{state.get('step')}」。",
                        "報告已經照常更新。",
                        "",
                        f"報告：{mailer.REPORT_URL}",
                    ]))
        state = {"failing": False, "notified": False}

    note = ""
    if mail:
        try:
            mailer.send([mail])
            print(f"寄出：{mail[0]}", flush=True)
            if failure:
                state["notified"] = True
        except mailer.MailError as e:
            # 失敗信寄不出去：下一輪再試。恢復信寄不出去就算了，不要一直卡著。
            note = f"（{'失敗' if failure else '恢復'}通知寄不出去：{e}）"
            print(note, flush=True)
    DATA_DIR.mkdir(exist_ok=True)
    save_json(SCHEDULE_STATE, state)
    return note


# ── 主流程 ───────────────────────────────────────────────

def main():
    started = now_local()
    print(f"[{started.strftime(TIME_FMT)}] ===== 每小時排程開始 =====", flush=True)
    sent_before = len(load_json(ALERT_STATE, {}).get("sent", []))
    done, failure = [], None
    try:
        for script, name in STEPS:
            run_step(script, name)
            done.append(script)
        publish()
        done.append(PUBLISH_STEP)
    except StepFailed as e:
        failure = e
    except Exception:
        failure = StepFailed("排程本身", traceback.format_exc())

    alerts_sent = len(load_json(ALERT_STATE, {}).get("sent", [])) - sent_before
    mail_note = notify(started, failure)
    write_run_log(started, failure is None, done, max(alerts_sent, 0), failure, mail_note)

    if failure:
        if failure.step in (PUBLISH_STEP, "排程本身"):  # 這兩種的訊息沒有被印過
            print(failure.output, flush=True)
        sys.exit(f"失敗在「{failure.step}」，後面的步驟都沒跑。")
    print(f"[{now_local().strftime(TIME_FMT)}] ===== 完成 =====", flush=True)


if __name__ == "__main__":
    runlog.run(main)
