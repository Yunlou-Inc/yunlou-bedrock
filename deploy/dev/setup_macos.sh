#!/usr/bin/env bash
# 云楼·磐石 本地开发环境一键初始化（macOS 10.15+ 原生，不用 Docker）
#
# 本脚本只负责让"本项目自身"的代码能在本机跑起来：
#   1) 建 Python 虚拟环境 .venv（已 gitignore）
#   2) 装项目依赖（requirements-dev.txt：FastAPI 桥接 + pytest + flake8）
#   3) 跑一次全量测试自检（143 项纯逻辑判据）
#
# 明确不做：不 clone Odoo、不装 Odoo 依赖、不建库、不起 odoo-bin。
# 本项目的账本/对账/促销/切换判据全是纯逻辑（只依赖标准库 decimal），
# 硬件桥接是独立 FastAPI 服务——两者都不需要 Odoo 运行时或数据库。
# PostgreSQL 只在生产 Docker 编排里给 Odoo 承载层用，本地开发阶段不碰它。
#
# 前置（按需补，本脚本不 brew install，避免改动你本机环境）：
#   xcode-select --install          # 编译 C 扩展需要
#   brew install python@3.11        # 项目需 Python 3.8+；用系统自带也行，建议 3.11
#
# 用法：
#   bash deploy/dev/setup_macos.sh
#   # 若系统 Python 太旧或多版本共存：
#   PYTHON_BIN=$(brew --prefix python@3.11)/bin/python3.11 bash deploy/dev/setup_macos.sh

set -euo pipefail

DEV_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PROJECT_ROOT="$(cd "$DEV_DIR/../.." && pwd)"

echo "==> 云楼·磐石 本地开发环境初始化（macOS 原生，只用项目自身代码）"
echo "    项目根目录：$PROJECT_ROOT"

# ---- 1) 建 venv ----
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

# Python 版本检查（项目纯逻辑需 3.8+；测试与桥接在 3.11 验证过）
"$PY" - <<'PY'
import sys
if sys.version_info < (3, 8):
    sys.exit("错误：项目需要 Python 3.8+，当前 %s；请用 python@3.11" % sys.version.split()[0])
print("    Python 版本：%s ✓" % sys.version.split()[0])
PY

# ---- 2) 安装项目依赖 ----
echo "==> 安装项目开发依赖（requirements-dev.txt）"
"$PIP" install --upgrade pip >/dev/null
"$PIP" install -r "$DEV_DIR/requirements-dev.txt"

# ---- 3) 测试自检 ----
echo "==> 跑全量测试自检（PYTEST_DISABLE_PLUGIN_AUTOLOAD 规避本机插件冲突，与 CI 一致）"
cd "$PROJECT_ROOT"
PYTEST_DISABLE_PLUGIN_AUTOLOAD=1 "$PY" -m pytest -q tests/

echo ""
echo "==> 初始化完成！下一步："
echo "    1) 跑测试：      bash deploy/dev/run_tests.sh"
echo "    2) 起硬件桥接：  bash deploy/dev/start_bridge.sh --reload"
echo "    3) 健康检查：    curl http://127.0.0.1:8765/status"
echo ""
echo "说明：本项目当前阶段不需要 Odoo 运行时或 PostgreSQL；"
echo "      对账/切换/促销/账本等判据都是纯逻辑，直接跑 Python 即可。"
