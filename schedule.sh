#!/bin/zsh
# 每小時排程的安裝、查看、移除（用 macOS 內建的 launchd）。
#
#   ./schedule.sh install   設定排程（裝好會馬上跑一次，之後每小時一次）
#   ./schedule.sh install 120   測試用：改成每 120 秒一次（再跑一次不帶秒數的 install 就改回每小時）
#   ./schedule.sh status    看排程有沒有在、上次結束代碼是多少
#   ./schedule.sh run       現在手動觸發一次
#   ./schedule.sh remove    整個移除排程（停掉並刪掉設定檔）
#
# 排程設定檔：~/Library/LaunchAgents/com.aicourse.a-board-tracker.hourly.plist
# 每次執行的輸出：data/schedule.log；每支程式成功或失敗：data/run.log
set -e

LABEL="com.aicourse.a-board-tracker.hourly"
PLIST="$HOME/Library/LaunchAgents/$LABEL.plist"
ROOT="${0:A:h}"
PYTHON="$(command -v python3)"
DOMAIN="gui/$(id -u)"

case "$1" in
  install)
    INTERVAL="${2:-3600}"
    [[ "$INTERVAL" == <-> && "$INTERVAL" -ge 60 ]] || { echo "秒數要是 60 以上的整數"; exit 1; }
    mkdir -p "$HOME/Library/LaunchAgents" "$ROOT/data"
    # 排程在背景跑，沒有終端機的環境變數，這裡把需要的帶進去（都不是密碼）。
    extra_env=""
    for name in GIT_CONFIG_GLOBAL GH_CONFIG_DIR; do
      value="${(P)name}"
      [[ -n "$value" ]] && extra_env+="    <key>$name</key><string>$value</string>"$'\n'
    done
    cat > "$PLIST" <<EOF
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
  <key>Label</key><string>$LABEL</string>
  <key>ProgramArguments</key>
  <array>
    <string>$PYTHON</string>
    <string>$ROOT/run_hourly.py</string>
  </array>
  <key>WorkingDirectory</key><string>$ROOT</string>
  <key>StartInterval</key><integer>$INTERVAL</integer>
  <key>RunAtLoad</key><true/>
  <key>StandardOutPath</key><string>$ROOT/data/schedule.log</string>
  <key>StandardErrorPath</key><string>$ROOT/data/schedule.log</string>
  <key>EnvironmentVariables</key>
  <dict>
    <key>PATH</key><string>/opt/homebrew/bin:/usr/local/bin:${PYTHON:h}:/usr/bin:/bin</string>
    <key>LANG</key><string>zh_TW.UTF-8</string>
    <key>PYTHONIOENCODING</key><string>utf-8</string>
$extra_env  </dict>
</dict>
</plist>
EOF
    launchctl bootout "$DOMAIN/$LABEL" 2>/dev/null || true
    launchctl bootstrap "$DOMAIN" "$PLIST"
    echo "排程設好了：$LABEL，每 $INTERVAL 秒跑一次（現在先跑一次）。"
    echo "設定檔：$PLIST"
    ;;
  status)
    if launchctl print "$DOMAIN/$LABEL" >/dev/null 2>&1; then
      echo "排程在：$LABEL"
      launchctl print "$DOMAIN/$LABEL" | grep -E '^\s*(state|last exit code|run interval|runs) ' || true
    else
      echo "沒有排程（$LABEL 不在）。"
    fi
    [[ -f "$ROOT/data/run.log" ]] && { echo "--- data/run.log 最後 8 行"; tail -8 "$ROOT/data/run.log"; }
    ;;
  run)
    launchctl kickstart "$DOMAIN/$LABEL"
    echo "已經觸發，輸出在 data/schedule.log。"
    ;;
  remove)
    launchctl bootout "$DOMAIN/$LABEL" 2>/dev/null || true
    rm -f "$PLIST"
    echo "排程移除了：$LABEL 已停止，設定檔已刪除。"
    echo "（data/ 裡的紀錄和 data/alert_state.json 還在，不需要可以自己刪。）"
    ;;
  *)
    echo "用法：./schedule.sh install | status | run | remove"
    exit 1
    ;;
esac
