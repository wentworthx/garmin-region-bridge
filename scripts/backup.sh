#!/bin/bash
# 备份 SQLite（在线 backup API）、token、LaunchAgent 配置和少量状态文件。
# 备份包含 token 和健康/GPS 数据，默认 600，务必加密后再离开本机。
set -euo pipefail

PROJECT="$(cd "$(dirname "$0")/.." && pwd)"
PY="$PROJECT/bridge/.venv/bin/python"
[ -x "$PY" ] || PY="$(command -v python3)"
HOME_DIR="${GARMIN_BRIDGE_HOME:-$HOME/.garmin-bridge}"
SYNC_LABEL="${GARMIN_BRIDGE_SYNC_LABEL:-com.garmin-region-bridge.sync}"
API_LABEL="${GARMIN_BRIDGE_API_LABEL:-com.garmin-region-bridge.api}"
DEST="${1:-$HOME_DIR/backups}"
STAMP="$(date +%Y%m%d-%H%M%S)"
STAGE="$DEST/.stage-$STAMP"
ARCHIVE="$DEST/garmin-bridge-backup-$STAMP.tar.gz"

mkdir -p "$DEST" "$STAGE"
chmod 700 "$DEST" "$STAGE"

backup_sqlite() {
  local src="$1"
  local dst="$2"
  [ -f "$src" ] || return 0
  "$PY" - "$src" "$dst" <<'PY'
import sqlite3, sys
src = sqlite3.connect(f"file:{sys.argv[1]}?mode=ro", uri=True, timeout=10)
dst = sqlite3.connect(sys.argv[2])
try:
    src.backup(dst)
finally:
    dst.close()
    src.close()
PY
  chmod 600 "$dst"
}

backup_sqlite "$HOME_DIR/sync.sqlite3" "$STAGE/sync.sqlite3"
backup_sqlite "$HOME_DIR/garmin.db" "$STAGE/garmin.db"

copy_if_exists() {
  local src="$1"
  local name="$2"
  if [ -f "$src" ] && [ ! -L "$src" ]; then
    cp "$src" "$STAGE/$name"
    chmod 600 "$STAGE/$name"
  fi
}

copy_if_exists "$HOME_DIR/cn.json" "cn.json"
copy_if_exists "$HOME_DIR/intl.json" "intl.json"
copy_if_exists "$HOME_DIR/api-token" "api-token"
copy_if_exists "$HOME_DIR/schedule.json" "schedule.json"
copy_if_exists "$HOME_DIR/cn-remote-snapshot.json" "cn-remote-snapshot.json"
copy_if_exists "$HOME_DIR/consistency.json" "consistency.json"
copy_if_exists "$HOME_DIR/service-status.json" "service-status.json"
copy_if_exists "$HOME_DIR/service-paused.json" "service-paused.json"
copy_if_exists "$HOME/Library/LaunchAgents/$SYNC_LABEL.plist" "$SYNC_LABEL.plist"
copy_if_exists "$HOME/Library/LaunchAgents/$API_LABEL.plist" "$API_LABEL.plist"

(
  cd "$STAGE"
  find . -maxdepth 1 -type f ! -name 'MANIFEST.sha256' -exec shasum -a 256 {} + > MANIFEST.sha256
  chmod 600 *
  COPYFILE_DISABLE=1 tar -czf "$ARCHIVE" .
)
chmod 600 "$ARCHIVE"
rm -rf "$STAGE"

echo "备份完成: $ARCHIVE"
echo "大小: $(du -h "$ARCHIVE" | awk '{print $1}')"
echo "包含: SQLite、token、schedule.json、LaunchAgent plist、服务状态"
echo "安全: 备份含 token/健康/GPS 数据，权限 600；离开本机前请用加密卷或 age/openssl 加密。"
