"""每小時跑一次的總流程（排程叫的就是這支）。

順序：抓 GitHub → 抓論壇 → 合併 → 分類 → 緊急通知 → 建議做法 → 產生報告 → 推上網
- 任何一步失敗就停在那裡，後面都不跑。每一步自己會在 data/run.log 留一行紀錄。
- 緊急通知排在分類後面、建議做法前面：通知不用等後面比較慢的步驟，後面失敗也不影響寄信。
- 沒有新貼文時，每一步都沿用上次 Claude Code 的結果，不會重叫。
- 報告「有變」才推上 GitHub。比的時候不算最上面「最後更新」那一條，不然每小時都會變。
  推的時候只會存 docs/index.html 一個檔案；如果本機有別的還沒推的版本，就不推，留紀錄等人處理。

用法：python3 run_hourly.py
"""

import re
import shutil
import subprocess
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path
import runlog

ROOT = Path(__file__).resolve().parent
REPORT_FILE = ROOT / "data" / "report.html"
PUBLISHED_FILE = ROOT / "docs" / "index.html"
PUBLISHED_PATH = "docs/index.html"
LOCAL_TZ = timezone(timedelta(hours=8))

STEPS = [
    "fetch_github.py",
    "fetch_forum.py",
    "merge_feedback.py",
    "classify_feedback.py",
    "alert_urgent.py",
    "suggest_fixes.py",
    "build_report.py",
]


def stamp():
    return datetime.now(LOCAL_TZ).strftime("%Y-%m-%d %H:%M:%S")


def run_step(script):
    print(f"[{stamp()}] ▶ {script}", flush=True)
    proc = subprocess.run([sys.executable, str(ROOT / script)], cwd=ROOT)
    if proc.returncode != 0:
        sys.exit(f"{script} 失敗（結束代碼 {proc.returncode}），後面的步驟都沒跑。原因看 data/run.log。")


def git(*args, check=True):
    proc = subprocess.run(["git", *args], cwd=ROOT, capture_output=True, text=True)
    if check and proc.returncode != 0:
        sys.exit(f"git {args[0]} 失敗：{proc.stderr.strip()[:300]}")
    return proc.stdout.strip()


def without_update_line(text):
    return re.sub(r'<div class="updated">.*?</div>', "", text, count=1, flags=re.S)


def publish():
    new = REPORT_FILE.read_text(encoding="utf-8")
    old = PUBLISHED_FILE.read_text(encoding="utf-8") if PUBLISHED_FILE.exists() else ""
    if without_update_line(new) != without_update_line(old):
        shutil.copyfile(REPORT_FILE, PUBLISHED_FILE)
        # 指定路徑的 commit：只存這一個檔案，就算暫存區裡有別的東西也不會帶進去。
        git("commit", "-q", "-m", f"自動更新報告 {datetime.now(LOCAL_TZ).strftime('%Y-%m-%d %H:%M')}",
            "--", PUBLISHED_PATH)
        print("報告內容有變，存了一個版本。", flush=True)
    else:
        print("報告內容沒變，不推。", flush=True)

    if git("rev-parse", "--abbrev-ref", "HEAD") != "main":
        sys.exit("目前不在 main 分支，不推。")
    ahead = git("rev-list", "origin/main..HEAD").split()
    if not ahead:
        return
    # 只推排程自己存的版本（只改 docs/index.html）。有人手動存了別的版本，就不要替他推。
    for sha in ahead:
        files = git("diff-tree", "--no-commit-id", "--name-only", "-r", sha).split("\n")
        if files != [PUBLISHED_PATH]:
            sys.exit(f"本機有還沒推的版本 {sha[:7]} 改了別的檔案，排程不替你推。請手動確認後再推。")
    git("push", "-q", "origin", "main")
    print(f"推上 GitHub 了（{len(ahead)} 個版本）。", flush=True)


def main():
    print(f"[{stamp()}] ===== 每小時排程開始 =====", flush=True)
    for script in STEPS:
        run_step(script)
    publish()
    print(f"[{stamp()}] ===== 完成 =====", flush=True)


if __name__ == "__main__":
    runlog.run(main)
