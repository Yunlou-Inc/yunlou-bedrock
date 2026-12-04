#!/usr/bin/env python3
"""库存对账脚本（TC-2.3.6，第二个硬停止点）。

账面 stock.quant vs 库存流水累计，差异必须为 0，否则修正后重跑。

设计：对账算法 reconcile / verify_reconcile 是纯逻辑（在 ylb_inventory ledger），
本脚本说明如何落地调用；CI 用纯逻辑单测保证算法正确。

落地调用（在 Odoo 环境）：
    for product in products:
        ok, diff = env["stock.quant"].verify_stock_reconcile(product)
        if not ok: 进人工差异队列
"""

from pathlib import Path
import sys

_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(_ROOT / "addons" / "ylb_inventory" / "models"))
import ledger  # noqa: E402


def reconcile_from_rows(initial_on_hand, rows):
    """给脚本/测试用的纯函数入口：rows 为 [{"qty": ...}, ...]。"""
    return ledger.reconcile(initial_on_hand, rows)


def main(argv):
    print(__doc__)
    print("对账判据（纯逻辑，CI 单测覆盖）：")
    rows = [
        {"qty": 100, "type": "receive"},
        {"qty": -10, "type": "deduct"},
    ]
    expected = reconcile_from_rows(0, rows)
    ok, diff = ledger.verify_reconcile(90, expected)
    print(f"  入100卖10 → 预期账面 {expected}，实盘 90，对平={ok}，差异={diff}")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv))
