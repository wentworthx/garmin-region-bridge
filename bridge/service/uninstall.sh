#!/bin/bash
# 卸载 LaunchAgent；保留 token、SQLite、日志和报告。
set -euo pipefail

LABEL="${GARMIN_BRIDGE_SYNC_LABEL:-com.garmin-region-bridge.sync}"
PLIST="$HOME/Library/LaunchAgents/$LABEL.plist"
UID_NUM="$(id -u)"

launchctl bootout "gui/$UID_NUM" "$PLIST" >/dev/null 2>&1 || true
rm -f "$PLIST"
echo "已卸载 ${LABEL}（token、数据库、日志和报告未删除）"
