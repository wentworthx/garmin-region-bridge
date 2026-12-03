#!/bin/bash
# token 失效/风控暂停后：重新 login 并确认 token 可用，再运行本脚本恢复定时同步。
set -euo pipefail

PROJECT="$(cd "$(dirname "$0")/.." && pwd)"
HOME_DIR="${GARMIN_BRIDGE_HOME:-$HOME/.garmin-bridge}"
LABEL="${GARMIN_BRIDGE_SYNC_LABEL:-com.garmin-region-bridge.sync}"
UID_NUM="$(id -u)"
PAUSED="$HOME_DIR/service-paused.json"

if [ -f "$PAUSED" ]; then
  echo "清理暂停标记: $PAUSED"
  rm -f "$PAUSED"
fi

launchctl kickstart -k "gui/$UID_NUM/$LABEL" 2>/dev/null || true
sleep 2
"$PROJECT/service/status.sh"
