#!/bin/bash
# 手动触发一次与 launchd 相同的服务 runner（优先使用 Application Support 运行时）。
set -euo pipefail

PROJECT="$(cd "$(dirname "$0")/.." && pwd)"
RUNTIME="${GARMIN_BRIDGE_RUNTIME:-$HOME/Library/Application Support/garmin-region-bridge-runtime}"
if [ -x "$RUNTIME/.venv/bin/python" ] && [ -f "$RUNTIME/service/runner.py" ]; then
  exec "$RUNTIME/.venv/bin/python" "$RUNTIME/service/runner.py"
fi
exec "$PROJECT/.venv/bin/python" "$PROJECT/service/runner.py"
