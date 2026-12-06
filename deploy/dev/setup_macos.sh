#!/usr/bin/env bash
# 云楼·磐石 本地开发环境一键初始化（macOS 10.15+ 原生，不用 Docker）
#
# 前置（用户自行准备，本脚本不 brew install，避免改动你已有的 PostgreSQL）：
#   1) Xcode CLT：xcode-select --install
#   2) Python 3.11：brew install python@3.11  或  pyenv install 3.11
#   3) PostgreSQL 已安装并在跑（你已装，跳过）
#   4) Odoo 17 源码：clone 到某目录（下方 ODOO_SRC 指定）
#
# 用法：
#   cp deploy/dev/local.env.example deploy/dev/local.env   # 填真实本机值
#   bash deploy/dev/setup_macos.sh
#
# 本脚本做五件事（幂等，可重复跑）：
#   1) 读 local.env，校验必填项
#   2) 在项目根建 .venv 虚拟环境
#   3) pip 安装项目依赖 requirements-dev.txt + Odoo 源码 requirements.txt
#   4) 校验 Odoo 源码存在且版本正确
#   5) 由 odoo.conf.example 渲染生成 odoo.conf

set -euo pipefail

DEV_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PROJECT_ROOT="$(cd "$DEV_DIR/../.." && pwd)"
ENV_FILE="$DEV_DIR/local.env"

echo "==> 云楼·磐石 本地开发环境初始化（macOS 原生）"
echo "    项目根目录：$PROJECT_ROOT"

# ---- 1) 读 local.env ----
if [ ! -f "$ENV_FILE" ]; then
  echo "错误：未找到 $ENV_FILE" >&2
  echo "请先：cp deploy/dev/local.env.example deploy/dev/local.env 并填写" >&2
  exit 1
fi

# 逐行读 KEY=VALUE（忽略注释/空行），用 Python 导出为 shell 可 source 的形式，
# 避免 macOS bash 3.2 没有 declare -A 的问题。
eval "$(python3 - "$ENV_FILE" <<'PY'
import sys
for line in open(sys.argv[1], encoding="utf-8"):
    line = line.strip()
    if not line or line.startswith("#") or "=" not in line:
        continue
    k, v = line.split("=", 1)
    # 仅导出安全字符，值内单引号转义
    v = v.replace("'", "'\\''")
    print("export %s='%s'" % (k, v))
PY
)"

# 必填校验
for key in PG_HOST PG_PORT PG_USER PG_PASSWORD PG_DB ODOO_SRC; do
  val="${!key:-}"
  if [ -z "$val" ] || case "$val" in change-me*) true;; *) false;; esac; then
    echo "错误：$key 未在 local.env 中有效填写（当前：${val:-空}）" >&2
    exit 1
  fi
done

ODOO_SRC="${ODOO_SRC/#\~/$HOME}"  # 展开 ~

# ---- 2) 建 venv ----
VENV="$PROJECT_ROOT/.venv"
PY_BIN="${PYTHON_BIN:-python3}"
if [ ! -x "$VENV/bin/python" ]; then
  echo "==> 创建虚拟环境 $VENV（用 $PY_BIN）"
  "$PY_BIN" -m venv "$VENV"
else
  echo "==> 虚拟环境已存在，跳过创建"
fi
PIP="$VENV/bin/pip"
PY="$VENV/bin/python"

# Python 版本检查（Odoo 17 需 3.10+）
"$PY" - <<'PY'
import sys
if sys.version_info < (3, 10):
    sys.exit("错误：Odoo 17 需要 Python 3.10+，当前 %s；请用 python@3.11" % sys.version.split()[0])
print("    Python 版本：%s ✓" % sys.version.split()[0])
PY

# ---- 3) 安装依赖 ----
echo "==> 安装项目开发依赖（requirements-dev.txt）"
"$PIP" install --upgrade pip >/dev/null
"$PIP" install -r "$DEV_DIR/requirements-dev.txt"

if [ -f "$ODOO_SRC/requirements.txt" ]; then
  echo "==> 安装 Odoo 源码依赖（$ODOO_SRC/requirements.txt，可能较慢）"
  "$PIP" install -r "$ODOO_SRC/requirements.txt" || \
    echo "警告：Odoo 依赖安装未完全成功，若缺 lxml/psycopg2 请见 DEV-MACOS.md 排错章节"
else
  echo "警告：未找到 $ODOO_SRC/requirements.txt，请确认 ODOO_SRC 指向 Odoo 17 源码根目录"
fi

# ---- 4) 校验 Odoo 源码 ----
if [ ! -f "$ODOO_SRC/odoo-bin" ]; then
  echo "错误：$ODOO_SRC 下未找到 odoo-bin，请确认 ODOO_SRC 指向 Odoo 17 源码根目录" >&2
  echo "获取方式见 DEV-MACOS.md 第 2 节" >&2
  exit 1
fi
echo "==> Odoo 源码校验通过：$ODOO_SRC/odoo-bin ✓"

# ---- 5) 渲染 odoo.conf ----
echo "==> 渲染生成 odoo.conf"
"$PY" - "$DEV_DIR/odoo.conf.example" "$DEV_DIR/odoo.conf" "$ODOO_SRC" "$PROJECT_ROOT" <<'PY'
import sys
tpl_path, out_path, odoo_src, project_root = sys.argv[1:5]
import os
env = os.environ
repl = {
    "__ODOO_SRC__": odoo_src,
    "__PROJECT_ROOT__": project_root,
    "__PG_HOST__": env.get("PG_HOST", "127.0.0.1"),
    "__PG_PORT__": env.get("PG_PORT", "5432"),
    "__PG_USER__": env.get("PG_USER", "odoo"),
    "__PG_PASSWORD__": env.get("PG_PASSWORD", ""),
    "__PG_DB__": env.get("PG_DB", "ylb_dev"),
    "__ODOO_HTTP_PORT__": env.get("ODOO_HTTP_PORT", "8069"),
    "__ODOO_ADMIN_PASSWD__": env.get("ODOO_ADMIN_PASSWD", "admin"),
}
s = open(tpl_path, encoding="utf-8").read()
for k, v in repl.items():
    s = s.replace(k, v)
open(out_path, "w", encoding="utf-8").write(s)
print("    已生成 %s" % out_path)
PY

echo ""
echo "==> 初始化完成！下一步："
echo "    1) 建库建角色：bash deploy/dev/init_db.sh"
echo "    2) 启动 Odoo：  bash deploy/dev/start_odoo.sh"
echo "    3) 启动桥接：  bash deploy/dev/start_bridge.sh"
echo "    4) 跑测试：    .venv/bin/python -m pytest -q tests/"
