#!/usr/bin/env bash
# 云楼·磐石 本地开发：初始化 PostgreSQL 角色/数据库 + 安装 ylb_* 模块（macOS 原生）
#
# 前置：已跑过 setup_macos.sh（.venv / odoo.conf / Odoo 源码就绪）
# 用法：bash deploy/dev/init_db.sh
#
# 幂等：角色/库已存在会跳过；模块用 -i 安装，重复跑不会重复装。
# 需要你的 macOS 用户能用 psql 连上本地 PG（Homebrew PG 默认 superuser = 你的登录名）。

set -euo pipefail

DEV_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PROJECT_ROOT="$(cd "$DEV_DIR/../.." && pwd)"
ENV_FILE="$DEV_DIR/local.env"

if [ ! -f "$ENV_FILE" ]; then
  echo "错误：请先配置 local.env" >&2
  exit 1
fi

eval "$(python3 - "$ENV_FILE" <<'PY'
import sys
for line in open(sys.argv[1], encoding="utf-8"):
    line = line.strip()
    if not line or line.startswith("#") or "=" not in line:
        continue
    k, v = line.split("=", 1)
    print("export %s='%s'" % (k, v.replace("'", "'\\''")))
PY
)"

ODOO_SRC="${ODOO_SRC/#\~/$HOME}"
PY="$PROJECT_ROOT/.venv/bin/python"
ODOO_BIN="$ODOO_SRC/odoo-bin"
CONF="$DEV_DIR/odoo.conf"

if [ ! -x "$PY" ] || [ ! -f "$ODOO_BIN" ] || [ ! -f "$CONF" ]; then
  echo "错误：环境未就绪，请先跑 bash deploy/dev/setup_macos.sh" >&2
  exit 1
fi

# ---- 1) 建 PostgreSQL 角色与数据库（幂等）----
echo "==> 检查/创建 PostgreSQL 角色：$PG_USER"
# 用当前系统用户连本地 PG 执行管理命令（Homebrew PG 的默认 superuser）
if psql -h "$PG_HOST" -p "$PG_PORT" -U "$(whoami)" -d postgres -tAc \
   "SELECT 1 FROM pg_roles WHERE rolname='$PG_USER'" 2>/dev/null | grep -q 1; then
  echo "    角色 $PG_USER 已存在，跳过"
else
  echo "    创建角色 $PG_USER ..."
  # 若当前用户非 superuser，此处可能失败，提示手工执行
  psql -h "$PG_HOST" -p "$PG_PORT" -U "$(whoami)" -d postgres -c \
    "CREATE ROLE $PG_USER LOGIN PASSWORD '$PG_PASSWORD' CREATEDB;" || {
      echo "错误：建角色失败。若当前用户无建角色权限，请在 psql 中用超级用户手工执行：" >&2
      echo "  CREATE ROLE $PG_USER LOGIN PASSWORD '$PG_PASSWORD' CREATEDB;" >&2
      exit 1
    }
fi

echo "==> 检查/创建数据库：$PG_DB"
if psql -h "$PG_HOST" -p "$PG_PORT" -U "$(whoami)" -d postgres -tAc \
   "SELECT 1 FROM pg_database WHERE datname='$PG_DB'" 2>/dev/null | grep -q 1; then
  echo "    数据库 $PG_DB 已存在，跳过"
else
  createdb -h "$PG_HOST" -p "$PG_PORT" -U "$(whoami)" -O "$PG_USER" "$PG_DB" || {
    echo "错误：建库失败，请手工执行：createdb -O $PG_USER $PG_DB" >&2
    exit 1
  }
  echo "    数据库 $PG_DB 已创建（owner=$PG_USER）"
fi

# ---- 2) 安装 Odoo 基础 + ylb 模块 ----
# 只装一期模块；二期模块（ylb_scale/ylb_promo_pro/ylb_multi_store/ylb_offline）
# 按 18-P6施工卡需单独门禁放行后再装，默认不装。
MODULES="base,web,mail,product,stock,point_of_sale,ylb_base,ylb_pos_ext,ylb_product,ylb_member,ylb_inventory,ylb_promo,ylb_payment,ylb_fiscal,ylb_hardware"

echo "==> 安装模块：$MODULES"
echo "    （首次初始化较慢，请耐心等待）"
"$PY" "$ODOO_BIN" -c "$CONF" -d "$PG_DB" \
  -i "$MODULES" --stop-after-init --without-demo=all --no-http

echo ""
echo "==> 数据库初始化完成！启动：bash deploy/dev/start_odoo.sh"
echo "    访问 http://127.0.0.1:$ODOO_HTTP_PORT"
