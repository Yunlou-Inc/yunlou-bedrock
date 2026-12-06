#!/usr/bin/env bash
# 跑项目全量测试与静态检查（不依赖 Odoo / 数据库）
# 用法：bash deploy/dev/run_tests.sh
# 与 .github/workflows/ci.yml 同一套命令，本地绿 = CI 绿。

set -euo pipefail

DEV_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PROJECT_ROOT="$(cd "$DEV_DIR/../.." && pwd)"
cd "$PROJECT_ROOT"

PY="$PROJECT_ROOT/.venv/bin/python"
FLAKE8="$PROJECT_ROOT/.venv/bin/flake8"
if [ ! -x "$PY" ]; then
  echo "错误：未找到 .venv，请先跑 bash deploy/dev/setup_macos.sh" >&2
  exit 1
fi

echo "==> [1/2] pytest（143 项纯逻辑判据）"
PYTEST_DISABLE_PLUGIN_AUTOLOAD=1 "$PY" -m pytest -q tests/

echo "==> [2/2] flake8（CI 检查 tests/）"
"$FLAKE8" --max-line-length=100 --extend-ignore=E501,W503 tests/

echo "==> 全部通过 ✓ 本地绿灯，可提交"
