#!/bin/bash
# 安装/更新 sync LaunchAgent。
#
# 注意：macOS 的 TCC 会阻止后台 launchd 进程读取 ~/Documents 下的项目文件，
# 因此这里把运行时代码和 venv 复制到 ~/Library/Application Support，
# LaunchAgent 只从该目录启动；token/SQLite/日志仍统一放在 ~/.garmin-bridge。
set -euo pipefail

PROJECT="$(cd "$(dirname "$0")/.." && pwd)"
RUNTIME="${GARMIN_BRIDGE_RUNTIME:-$HOME/Library/Application Support/garmin-region-bridge-runtime}"
PY="$RUNTIME/.venv/bin/python"
HOME_DIR="${GARMIN_BRIDGE_HOME:-$HOME/.garmin-bridge}"
LABEL="${GARMIN_BRIDGE_SYNC_LABEL:-com.garmin-region-bridge.sync}"
PLIST_DIR="$HOME/Library/LaunchAgents"
PLIST="$PLIST_DIR/$LABEL.plist"
UID_NUM="$(id -u)"
PY_VERSION="${GARMIN_BRIDGE_PYTHON:-3.13}"
UV_BIN="$(command -v uv || true)"

if [ -z "$UV_BIN" ]; then
  echo "缺少 uv。请先安装 uv：https://docs.astral.sh/uv/" >&2
  exit 1
fi

mkdir -p "$RUNTIME/service" "$HOME_DIR/logs" "$HOME_DIR/reports/service" "$PLIST_DIR"
chmod 700 "$HOME_DIR" "$HOME_DIR/logs" "$HOME_DIR/reports" "$HOME_DIR/reports/service"

cp "$PROJECT/garmin_bridge.py" "$RUNTIME/garmin_bridge.py"
cp "$PROJECT/garmin_data.py" "$RUNTIME/garmin_data.py"
cp "$PROJECT/garmin_schedule.py" "$RUNTIME/garmin_schedule.py"
cp "$PROJECT/garmin_reconcile.py" "$RUNTIME/garmin_reconcile.py"
cp "$PROJECT/requirements.txt" "$RUNTIME/requirements.txt"
cp "$PROJECT/service/runner.py" "$RUNTIME/service/runner.py"
chmod 755 "$RUNTIME/service/runner.py" "$RUNTIME/garmin_schedule.py" "$RUNTIME/garmin_reconcile.py"

if [ ! -x "$PY" ]; then
  "$UV_BIN" venv "$RUNTIME/.venv" --python "$PY_VERSION"
fi

if ! "$PY" -c 'import garminconnect, fitdecode' >/dev/null 2>&1; then
  "$UV_BIN" pip install --python "$PY" -r "$RUNTIME/requirements.txt"
fi

# 按 ~/.garmin-bridge/schedule.json 生成 plist（默认每天 12:00 Asia/Shanghai）。
# 已有配置会被保留；没有配置文件时写入默认值。
"$PY" "$PROJECT/garmin_schedule.py" render \
  --plist "$PLIST" \
  --python-path "$PY" \
  --runtime "$RUNTIME" \
  --home "$HOME_DIR"

plutil -lint "$PLIST" >/dev/null

launchctl bootout "gui/$UID_NUM" "$PLIST" >/dev/null 2>&1 || true
launchctl bootstrap "gui/$UID_NUM" "$PLIST"
launchctl enable "gui/$UID_NUM/$LABEL" >/dev/null 2>&1 || true
launchctl kickstart -k "gui/$UID_NUM/$LABEL"

echo "已安装并触发一次: $LABEL"
echo "调度: $("$PY" "$PROJECT/garmin_schedule.py" get --home "$HOME_DIR" | tr '\n' ' ')"
echo "源码: $PROJECT"
echo "运行时: $RUNTIME"
echo "plist: $PLIST"
echo "状态: $PROJECT/service/status.sh"
echo "卸载: $PROJECT/service/uninstall.sh"
