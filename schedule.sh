#!/bin/zsh
# 排程的安裝、查看、移除（用 macOS 內建的 launchd）。一共兩個排程：
#   com.aicourse.a-board-tracker.hourly       每小時跑整個流程（run_hourly.py）
#   com.aicourse.a-board-tracker.stalecheck   每 30 分鐘檢查報告有沒有超過兩小時沒更新（check_stale.py）
#
#   ./schedule.sh install       設定兩個排程（裝好會馬上各跑一次）
#   ./schedule.sh install 120   測試用：主流程改成每 120 秒一次（再跑一次不帶秒數的 install 就改回每小時）
#   ./schedule.sh status        看排程有沒有在、上次結束代碼是多少
#   ./schedule.sh run           現在手動觸發一次主流程
#   ./schedule.sh stop          只停掉主流程（刪掉它的設定檔），過期檢查照跑
#   ./schedule.sh stalecheck 5 60   測試用：過期檢查改成「超過 5 分鐘就寄」、每 60 秒檢查一次
#                                   （改回來：./schedule.sh stalecheck，預設 120 分鐘、每 1800 秒）
#   ./schedule.sh remove        兩個排程都整個移除（停掉並刪掉設定檔）
#
# 設定檔：~/Library/LaunchAgents/<名稱>.plist
# 輸出：data/schedule.log、data/stalecheck.log；每次執行一行摘要：logs/run.log
set -e

MAIN="com.aicourse.a-board-tracker.hourly"
STALE="com.aicourse.a-board-tracker.stalecheck"
AGENTS="$HOME/Library/LaunchAgents"
ROOT="${0:A:h}"
PYTHON="$(command -v python3)"
DOMAIN="gui/$(id -u)"

write_plist() {  # 名稱 程式 間隔秒數 輸出檔 [程式的參數...]
  local extra_env="" args="" name value a
  for a in "${@:5}"; do args+="    <string>$a</string>"$'\n'; done
  # 排程在背景跑，沒有終端機的環境變數，這裡把需要的帶進去（都不是密碼）。
  for name in GIT_CONFIG_GLOBAL GH_CONFIG_DIR; do
    value="${(P)name}"
    [[ -n "$value" ]] && extra_env+="    <key>$name</key><string>$value</string>"$'\n'
  done
  cat > "$AGENTS/$1.plist" <<EOF
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
  <key>Label</key><string>$1</string>
  <key>ProgramArguments</key>
  <array>
    <string>$PYTHON</string>
    <string>$ROOT/$2</string>
$args  </array>
  <key>WorkingDirectory</key><string>$ROOT</string>
  <key>StartInterval</key><integer>$3</integer>
  <key>RunAtLoad</key><true/>
  <key>StandardOutPath</key><string>$ROOT/data/$4</string>
  <key>StandardErrorPath</key><string>$ROOT/data/$4</string>
  <key>EnvironmentVariables</key>
  <dict>
    <key>PATH</key><string>/opt/homebrew/bin:/usr/local/bin:${PYTHON:h}:/usr/bin:/bin:/usr/sbin:/sbin</string>
    <key>LANG</key><string>zh_TW.UTF-8</string>
    <key>PYTHONIOENCODING</key><string>utf-8</string>
$extra_env  </dict>
</dict>
</plist>
EOF
  launchctl bootout "$DOMAIN/$1" 2>/dev/null || true
  launchctl bootstrap "$DOMAIN" "$AGENTS/$1.plist"
}

case "$1" in
  install)
    INTERVAL="${2:-3600}"
    [[ "$INTERVAL" == <-> && "$INTERVAL" -ge 60 ]] || { echo "秒數要是 60 以上的整數"; exit 1; }
    mkdir -p "$AGENTS" "$ROOT/data" "$ROOT/logs"
    write_plist "$MAIN" run_hourly.py "$INTERVAL" schedule.log
    write_plist "$STALE" check_stale.py 1800 stalecheck.log --max-minutes 120
    echo "排程設好了："
    echo "  $MAIN：每 $INTERVAL 秒跑一次整個流程"
    echo "  $STALE：每 30 分鐘檢查報告有沒有超過兩小時沒更新"
    echo "（兩個都會先馬上跑一次）設定檔在 $AGENTS"
    ;;
  status)
    for label in "$MAIN" "$STALE"; do
      if launchctl print "$DOMAIN/$label" >/dev/null 2>&1; then
        echo "排程在：$label"
        launchctl print "$DOMAIN/$label" | grep -E '^\s*(state|last exit code|run interval|runs) = ' | sed -n '1,4p'
      else
        echo "沒有排程：$label"
      fi
    done
    [[ -f "$ROOT/logs/run.log" ]] && { echo "--- logs/run.log 最後 5 行"; tail -5 "$ROOT/logs/run.log"; }
    ;;
  stop)
    launchctl bootout "$DOMAIN/$MAIN" 2>/dev/null || true
    rm -f "$AGENTS/$MAIN.plist"
    echo "主流程停掉了：$MAIN（設定檔已刪除，重新開機也不會再跑）。"
    echo "過期檢查 $STALE 照跑；要一起停用 ./schedule.sh remove。要重新開始用 ./schedule.sh install。"
    ;;
  stalecheck)
    MINUTES="${2:-120}"; EVERY="${3:-1800}"
    [[ "$MINUTES" == <-> && "$MINUTES" -ge 1 && "$EVERY" == <-> && "$EVERY" -ge 60 ]] || { echo "用法：./schedule.sh stalecheck [分鐘] [檢查間隔秒數，60 以上]"; exit 1; }
    mkdir -p "$AGENTS" "$ROOT/data"
    write_plist "$STALE" check_stale.py "$EVERY" stalecheck.log --max-minutes "$MINUTES"
    echo "過期檢查改好了：報告超過 $MINUTES 分鐘沒更新就寄信，每 $EVERY 秒檢查一次（現在先跑一次）。"
    ;;
  run)
    launchctl kickstart "$DOMAIN/$MAIN"
    echo "已經觸發，輸出在 data/schedule.log，摘要在 logs/run.log。"
    ;;
  remove)
    for label in "$MAIN" "$STALE"; do
      launchctl bootout "$DOMAIN/$label" 2>/dev/null || true
      rm -f "$AGENTS/$label.plist"
      echo "移除了：$label"
    done
    echo "（data/ 和 logs/ 裡的紀錄還在，不需要可以自己刪。）"
    ;;
  *)
    echo "用法：./schedule.sh install [秒數] | status | run | stop | stalecheck [分鐘] [秒數] | remove"
    exit 1
    ;;
esac
