#!/usr/bin/env bash
# 启动硬件桥接服务（FastAPI，仅本地回环，Ctrl-C 停止）
# 用法：bash deploy/dev/start_bridge.sh [--reload]
# 前置：setup_macos.sh 已建 .venv 并装好 fastapi/uvicorn/pydantic
# 说明：监听 127.0.0.1，绝不暴露公网（28-安全与权限方案）
#       本服务是项目自身代码（bridge/main.py），不依赖 Odoo / 数据库。

set -euo pipefail

DEV_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PROJECT_ROOT="$(cd "$DEV_DIR/../.." && pwd)"

ENV_FILE="$DEV_DIR/local.env"
HOST="127.0.0.1"; PORT="8765"
if [ -f "$ENV_FILE" ]; then
  eval "$(python3 - "$ENV_FILE" <<'PY'
import sys
for line in open(sys.argv[1], encoding="utf-8"):
    line = line.strip()
    if not line or line.startswith("#") or "=" not in line: continue
    k, v = line.split("=", 1)
    if k in ("BRIDGE_HOST", "BRIDGE_PORT"):
        print("export %s='%s'" % (k, v.replace("'", "'\\''")))
PY
)"
  HOST="${BRIDGE_HOST:-$HOST}"; PORT="${BRIDGE_PORT:-$PORT}"
fi

UVICORN="$PROJECT_ROOT/.venv/bin/uvicorn"
if [ ! -x "$UVICORN" ]; then
  echo "错误：未找到 .venv/bin/uvicorn，请先跑 setup_macos.sh" >&2
  exit 1
fi

echo "==> 启动硬件桥接：http://$HOST:$PORT/status"
echo "    健康检查：curl http://$HOST:$PORT/status"
echo "    Ctrl-C 停止"

cd "$PROJECT_ROOT"
exec "$UVICORN" bridge.main:app --host "$HOST" --port "$PORT" "$@"
