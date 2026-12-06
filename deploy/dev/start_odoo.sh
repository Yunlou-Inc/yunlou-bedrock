#!/usr/bin/env bash
# 启动本地 Odoo（macOS 原生，前台运行，Ctrl-C 停止）
# 用法：bash deploy/dev/start_odoo.sh [额外 odoo 参数...]
#   例：bash deploy/dev/start_odoo.sh --dev=reload
# 前置：已跑 setup_macos.sh 与 init_db.sh

set -euo pipefail

DEV_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PROJECT_ROOT="$(cd "$DEV_DIR/../.." && pwd)"
ENV_FILE="$DEV_DIR/local.env"

if [ ! -f "$ENV_FILE" ]; then echo "错误：请先配置 local.env" >&2; exit 1; fi
eval "$(python3 - "$ENV_FILE" <<'PY'
import sys
for line in open(sys.argv[1], encoding="utf-8"):
    line = line.strip()
    if not line or line.startswith("#") or "=" not in line: continue
    k, v = line.split("=", 1)
    print("export %s='%s'" % (k, v.replace("'", "'\\''")))
PY
)"
ODOO_SRC="${ODOO_SRC/#\~/$HOME}"
PY="$PROJECT_ROOT/.venv/bin/python"
ODOO_BIN="$ODOO_SRC/odoo-bin"
CONF="$DEV_DIR/odoo.conf"
PG_DB="${PG_DB:-ylb_dev}"

if [ ! -x "$PY" ] || [ ! -f "$ODOO_BIN" ] || [ ! -f "$CONF" ]; then
  echo "错误：环境未就绪，先跑 setup_macos.sh" >&2; exit 1
fi

echo "==> 启动 Odoo：数据库 $PG_DB，配置 $CONF"
echo "    访问 http://127.0.0.1:${ODOO_HTTP_PORT:-8069} （默认账号 admin / local.env 中的 admin_passwd）"
echo "    Ctrl-C 停止"

cd "$PROJECT_ROOT"
exec "$PY" "$ODOO_BIN" -c "$CONF" -d "$PG_DB" "$@"
