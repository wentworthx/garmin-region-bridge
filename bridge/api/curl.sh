#!/bin/bash
# 用法: api/curl.sh /health [curl 额外参数...]
# 例:   api/curl.sh /api/v1/sync -X POST -H 'Content-Type: application/json' -d '{...}'
# 从 600 权限文件读取 token，不把 token 打印到终端。
set -euo pipefail

HOME_DIR="${GARMIN_BRIDGE_HOME:-$HOME/.garmin-bridge}"
BASE="${GARMIN_BRIDGE_API_BASE:-http://127.0.0.1:8765}"
TOKEN="$(cat "$HOME_DIR/api-token")"
PATH_PART="${1:-/health}"
if [ "$#" -gt 0 ]; then
  shift
fi
exec curl -sS -H "Authorization: Bearer $TOKEN" "$@" "$BASE$PATH_PART"
