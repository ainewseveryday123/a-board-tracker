"""每次執行都留下一行紀錄：什麼時候、哪一支程式、成功還是失敗、為什麼。

紀錄檔：data/run.log（data/ 不進版本）。一行一次，最新的在最下面，例如：
  2026-12-01 21:05:12  fetch_forum.py         失敗  論壇回傳 0 篇貼文…
  2026-12-01 21:05:40  classify_feedback.py   成功

用法：在每支程式最後
    if __name__ == "__main__":
        runlog.run(main)

失敗包括：程式自己用 sys.exit("原因") 停下來、結束代碼不是 0、或程式當掉（例外）。
當掉的話，完整的錯誤經過另外寫在同一個檔案裡，方便查。
寫進紀錄前，會把看起來像金鑰的字串遮掉。
"""

import re
import sys
import traceback
from datetime import datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent
LOG_FILE = ROOT / "data" / "run.log"
LOCAL_TZ = timezone(timedelta(hours=8))  # 台北時間

# 遮掉看起來像金鑰的字串，避免錯誤訊息把金鑰帶進紀錄檔
SECRET_PATTERNS = [
    re.compile(r"github_pat_[A-Za-z0-9_]{10,}"),
    re.compile(r"gh[pousr]_[A-Za-z0-9]{10,}"),
    re.compile(r"(?i)(bearer|token)(\s*[=:]\s*|\s+)[A-Za-z0-9_\-\.]{10,}"),
]


def redact(text):
    for pat in SECRET_PATTERNS:
        text = pat.sub("［已遮蔽］", text)
    return text


def write(script, ok, message="", detail=""):
    """寫一行紀錄。紀錄本身寫失敗也不要讓程式跟著失敗，只在畫面上提醒。"""
    now = datetime.now(LOCAL_TZ).strftime("%Y-%m-%d %H:%M:%S")
    status = "成功" if ok else "失敗"
    line = f"{now}  {script:<24}{status}  {' '.join(message.split())}".rstrip()
    try:
        LOG_FILE.parent.mkdir(exist_ok=True)
        with LOG_FILE.open("a", encoding="utf-8") as f:
            f.write(redact(line) + "\n")
            if detail:
                for d in redact(detail).rstrip().splitlines():
                    f.write(f"    | {d}\n")
    except OSError as e:
        print(f"（紀錄檔寫不進去：{e}）", file=sys.stderr)


def run(main):
    script = Path(sys.argv[0]).name
    try:
        main()
    except SystemExit as e:
        code = e.code
        if code is None or code == 0:
            write(script, True)
        elif isinstance(code, int):
            write(script, False, f"結束代碼 {code}")
        else:
            write(script, False, str(code))
        raise
    except KeyboardInterrupt:
        write(script, False, "被手動中斷")
        raise
    except Exception as e:  # 程式當掉
        write(script, False, f"程式當掉：{type(e).__name__}: {e}", traceback.format_exc())
        raise
    else:
        write(script, True)
