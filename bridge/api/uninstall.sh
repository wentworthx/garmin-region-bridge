#!/bin/bash
# 卸载 API LaunchAgent；保留数据、token 和日志。
set -euo pipefail

LABEL="${GARMIN_BRIDGE_API_LABEL:-com.garmin-region-bridge.api}"
PLIST="$HOME/Library/LaunchAgents/$LABEL.plist"
UID_NUM="$(id -u)"

launchctl bootout "gui/$UID_NUM" "$PLIST" >/dev/null 2>&1 || true
rm -f "$PLIST"
echo "已卸载 ${LABEL}（数据、token、日志未删除）"
