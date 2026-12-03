#!/bin/bash
# 安装 M3 REST API LaunchAgent（KeepAlive，默认监听 127.0.0.1:8765，Bearer 鉴权）。
set -euo pipefail

PROJECT="$(cd "$(dirname "$0")/.." && pwd)"
RUNTIME="${GARMIN_BRIDGE_RUNTIME:-$HOME/Library/Application Support/garmin-region-bridge-runtime}"
PY="$RUNTIME/.venv/bin/python"
HOME_DIR="${GARMIN_BRIDGE_HOME:-$HOME/.garmin-bridge}"
LABEL="${GARMIN_BRIDGE_API_LABEL:-com.garmin-region-bridge.api}"
SYNC_LABEL="${GARMIN_BRIDGE_SYNC_LABEL:-com.garmin-region-bridge.sync}"
API_HOST="${GARMIN_BRIDGE_API_HOST:-127.0.0.1}"
CORS_ORIGINS="${GARMIN_BRIDGE_CORS_ORIGINS:-}"
PLIST="$HOME/Library/LaunchAgents/$LABEL.plist"
UID_NUM="$(id -u)"

if [ ! -x "$PY" ]; then
  echo "缺少运行时 venv: $PY" >&2
  echo "请先运行 $PROJECT/service/install.sh" >&2
  exit 1
fi

mkdir -p "$RUNTIME/service" "$HOME_DIR/logs" "$HOME_DIR/reports/api" "$HOME/Library/LaunchAgents"
chmod 700 "$HOME_DIR" "$HOME_DIR/logs" "$HOME_DIR/reports" "$HOME_DIR/reports/api"

# 允许运行时 Python 接受局域网入站（macOS Application Firewall）
if [ -x /usr/libexec/ApplicationFirewall/socketfilterfw ]; then
  /usr/libexec/ApplicationFirewall/socketfilterfw --add "$PY" >/dev/null 2>&1 || true
  /usr/libexec/ApplicationFirewall/socketfilterfw --unblockapp "$PY" >/dev/null 2>&1 || true
fi

cp "$PROJECT/garmin_bridge.py" "$RUNTIME/garmin_bridge.py"
cp "$PROJECT/garmin_data.py" "$RUNTIME/garmin_data.py"
cp "$PROJECT/garmin_schedule.py" "$RUNTIME/garmin_schedule.py"
cp "$PROJECT/garmin_reconcile.py" "$RUNTIME/garmin_reconcile.py"
cp "$PROJECT/garmin_api.py" "$RUNTIME/garmin_api.py"
cp "$PROJECT/probe_metrics.py" "$RUNTIME/probe_metrics.py"
cp "$PROJECT/openapi.json" "$RUNTIME/openapi.json"
cp "$PROJECT/requirements.txt" "$RUNTIME/requirements.txt"
chmod 755 "$RUNTIME/garmin_api.py" "$RUNTIME/garmin_data.py" "$RUNTIME/garmin_schedule.py" "$RUNTIME/garmin_reconcile.py" "$RUNTIME/probe_metrics.py"

cat > "$PLIST" <<PLIST_EOF
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
  <key>Label</key>
  <string>$LABEL</string>
  <key>ProgramArguments</key>
  <array>
    <string>$PY</string>
    <string>$RUNTIME/garmin_api.py</string>
    <string>--host</string>
    <string>$API_HOST</string>
    <string>--port</string>
    <string>8765</string>
  </array>
  <key>WorkingDirectory</key>
  <string>$RUNTIME</string>
  <key>RunAtLoad</key>
  <true/>
  <key>KeepAlive</key>
  <true/>
  <key>ThrottleInterval</key>
  <integer>10</integer>
  <key>ProcessType</key>
  <string>Background</string>
  <key>EnvironmentVariables</key>
  <dict>
    <key>GARMIN_BRIDGE_HOME</key>
    <string>$HOME_DIR</string>
    <key>GARMIN_BRIDGE_RUNTIME</key>
    <string>$RUNTIME</string>
    <key>GARMIN_BRIDGE_SYNC_LABEL</key>
    <string>$SYNC_LABEL</string>
    <key>GARMIN_BRIDGE_CORS_ORIGINS</key>
    <string>$CORS_ORIGINS</string>
    <key>PYTHONUNBUFFERED</key>
    <string>1</string>
  </dict>
  <key>StandardOutPath</key>
  <string>/dev/null</string>
  <key>StandardErrorPath</key>
  <string>/dev/null</string>
</dict>
</plist>
PLIST_EOF

plutil -lint "$PLIST" >/dev/null
launchctl bootout "gui/$UID_NUM" "$PLIST" >/dev/null 2>&1 || true
launchctl bootstrap "gui/$UID_NUM" "$PLIST"
launchctl enable "gui/$UID_NUM/$LABEL" >/dev/null 2>&1 || true
launchctl kickstart -k "gui/$UID_NUM/$LABEL"

echo "已安装 API: $LABEL"
echo "监听: $API_HOST:8765（默认仅本机；0.0.0.0 仅用于可信局域网）"
echo "CORS: ${CORS_ORIGINS:-未启用}（不接受 *）"
echo "token: $HOME_DIR/api-token（600，内容不打印）"
echo "状态: $PROJECT/api/status.sh"
echo "卸载: $PROJECT/api/uninstall.sh"
