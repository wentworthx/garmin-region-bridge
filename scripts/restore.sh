#!/bin/bash
# 恢复备份到 staging 目录并校验；默认不覆盖正在运行的服务。
# 用法: scripts/restore.sh <backup.tar.gz> [target-dir]
set -euo pipefail

PROJECT="$(cd "$(dirname "$0")/.." && pwd)"
PY="$PROJECT/bridge/.venv/bin/python"
[ -x "$PY" ] || PY="$(command -v python3)"
HOME_DIR="${GARMIN_BRIDGE_HOME:-$HOME/.garmin-bridge}"
SYNC_LABEL="${GARMIN_BRIDGE_SYNC_LABEL:-com.garmin-region-bridge.sync}"
API_LABEL="${GARMIN_BRIDGE_API_LABEL:-com.garmin-region-bridge.api}"
ARCHIVE="${1:-}"
[ -n "$ARCHIVE" ] || { echo "用法: $0 <backup.tar.gz> [target-dir]" >&2; exit 2; }
[ -f "$ARCHIVE" ] || { echo "备份不存在: $ARCHIVE" >&2; exit 2; }
STAMP="$(date +%Y%m%d-%H%M%S)"
TARGET="${2:-$HOME_DIR/restore-$STAMP}"

mkdir -p "$TARGET"
chmod 700 "$TARGET"
COPYFILE_DISABLE=1 tar -xzf "$ARCHIVE" -C "$TARGET"

(
  cd "$TARGET"
  if [ -f MANIFEST.sha256 ]; then
    shasum -a 256 -c MANIFEST.sha256
  else
    echo "[warn] 备份中没有 MANIFEST.sha256，无法校验完整性" >&2
  fi
)

"$PY" - "$TARGET" <<'PY'
import sqlite3, sys
from pathlib import Path
target = Path(sys.argv[1])
for name in ("sync.sqlite3", "garmin.db"):
    path = target / name
    if not path.exists():
        print(f"{name}: missing")
        continue
    conn = sqlite3.connect(f"file:{path}?mode=ro", uri=True)
    try:
        result = conn.execute("PRAGMA integrity_check").fetchone()[0]
        print(f"{name}: integrity={result}")
    finally:
        conn.close()
PY

chmod 600 "$TARGET"/* 2>/dev/null || true

echo
echo "已恢复到 staging: $TARGET"
echo "未修改正在运行的 sync/api 服务。"
echo
echo "确认无误后，手动执行以下步骤（会短暂停服）："
echo "  1. 先做一次当前状态备份: $PROJECT/scripts/backup.sh"
echo "  2. 停服:"
echo "     launchctl bootout gui/$(id -u) \"\$HOME/Library/LaunchAgents/$SYNC_LABEL.plist\" || true"
echo "     launchctl bootout gui/$(id -u) \"\$HOME/Library/LaunchAgents/$API_LABEL.plist\" || true"
echo "  3. 复制:"
echo "     cp \"$TARGET/sync.sqlite3\" \"$HOME_DIR/sync.sqlite3\""
echo "     cp \"$TARGET/garmin.db\" \"$HOME_DIR/garmin.db\""
echo "     cp \"$TARGET/cn.json\" \"$HOME_DIR/cn.json\" 2>/dev/null || true"
echo "     cp \"$TARGET/intl.json\" \"$HOME_DIR/intl.json\" 2>/dev/null || true"
echo "     cp \"$TARGET/api-token\" \"$HOME_DIR/api-token\" 2>/dev/null || true"
echo "     cp \"$TARGET/schedule.json\" \"$HOME_DIR/schedule.json\" 2>/dev/null || true"
echo "     cp \"$TARGET/cn-remote-snapshot.json\" \"$HOME_DIR/cn-remote-snapshot.json\" 2>/dev/null || true"
echo "     cp \"$TARGET/consistency.json\" \"$HOME_DIR/consistency.json\" 2>/dev/null || true"
echo "     chmod 600 \"$HOME_DIR\"/*.sqlite3 \"$HOME_DIR\"/*.json \"$HOME_DIR/api-token\" 2>/dev/null || true"
echo "  4. 重新安装/加载服务:"
echo "     $PROJECT/bridge/service/install.sh"
echo "     $PROJECT/bridge/api/install.sh"
echo
echo "安全: 恢复目录/token/DB 都是敏感数据，确认后请删除 staging。"
