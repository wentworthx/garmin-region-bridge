#!/bin/bash
# 查看 API LaunchAgent、健康检查、监听端口和日志尾部。
set -u

PROJECT="$(cd "$(dirname "$0")/.." && pwd)"
PY="$PROJECT/.venv/bin/python"
HOME_DIR="${GARMIN_BRIDGE_HOME:-$HOME/.garmin-bridge}"
LABEL="${GARMIN_BRIDGE_API_LABEL:-com.garmin-region-bridge.api}"
UID_NUM="$(id -u)"
LOG="$HOME_DIR/logs/api.log"

echo "=== launchctl ==="
launchctl print "gui/$UID_NUM/$LABEL" 2>&1 | sed -n '1,55p' || true

echo
echo "=== LAN IP ==="
ipconfig getifaddr en0 2>/dev/null || ipconfig getifaddr en1 2>/dev/null || echo "未获取到局域网 IP"

echo
echo "=== health ==="
"$PY" - <<PY
import json, urllib.request
from pathlib import Path
token_path = Path("$HOME_DIR/api-token")
try:
    token = token_path.read_text().strip()
except Exception as exc:
    print("token 读取失败:", exc)
    raise SystemExit(0)
req = urllib.request.Request("http://127.0.0.1:8765/health")
req.add_header("Authorization", "Bearer " + token)
try:
    with urllib.request.urlopen(req, timeout=5) as resp:
        data = json.loads(resp.read())
    print(json.dumps(data, ensure_ascii=False, indent=2))
except Exception as exc:
    print("health 请求失败:", exc)
PY

echo
echo "=== listen ==="
lsof -nP -iTCP:8765 -sTCP:LISTEN 2>/dev/null || echo "8765 未监听"

echo
echo "=== api.log (tail) ==="
if [ -f "$LOG" ]; then
  tail -n 30 "$LOG"
else
  echo "尚无日志"
fi
