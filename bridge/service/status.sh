#!/bin/bash
# 查看 LaunchAgent、最近一次服务状态、暂停标记和日志尾部。
set -u

PROJECT="$(cd "$(dirname "$0")/.." && pwd)"
PY="$PROJECT/.venv/bin/python"
HOME_DIR="${GARMIN_BRIDGE_HOME:-$HOME/.garmin-bridge}"
LABEL="${GARMIN_BRIDGE_SYNC_LABEL:-com.garmin-region-bridge.sync}"
UID_NUM="$(id -u)"
STATUS="$HOME_DIR/service-status.json"
PAUSED="$HOME_DIR/service-paused.json"
LOG="$HOME_DIR/logs/service.log"

echo "=== launchctl ==="
launchctl print "gui/$UID_NUM/$LABEL" 2>&1 | sed -n '1,80p' || true

echo
echo "=== schedule ==="
if [ -x "$PY" ]; then
  "$PY" "$PROJECT/garmin_schedule.py" get --home "$HOME_DIR" 2>&1 || true
else
  cat "$HOME_DIR/schedule.json" 2>/dev/null || echo "尚无 schedule.json（默认每天 12:00）"
fi

echo
echo "=== service-status.json ==="
if [ -f "$STATUS" ]; then
  "$PY" -c 'import json,sys; print(json.dumps(json.load(open(sys.argv[1])), ensure_ascii=False, indent=2))' "$STATUS"
else
  echo "尚无状态文件（服务可能还没跑完第一次）"
fi

echo
echo "=== pause marker ==="
if [ -f "$PAUSED" ]; then
  "$PY" -c 'import json,sys; print(json.dumps(json.load(open(sys.argv[1])), ensure_ascii=False, indent=2))' "$PAUSED"
else
  echo "未暂停"
fi

echo
echo "=== service.log (tail) ==="
if [ -f "$LOG" ]; then
  tail -n 40 "$LOG"
else
  echo "尚无日志"
fi
