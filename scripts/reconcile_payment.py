#!/usr/bin/env python3
"""支付对账脚本（TC-3.2.5，第二道合规防线）。

每日拉网关对账单 vs 本地 ylb.payment，按 external_txn 比对，差异进人工队列。
对账算法在 addons/ylb_payment/scripts/reconcile_payment.py（纯逻辑，CI 单测覆盖）；
本脚本说明落地调用方式，并提供 --demo 用样例数据跑一遍。

验收：跑一天真实交易，差异为 0（22 号方案 M3/M4 门禁）。
"""

import importlib.util
import sys
from pathlib import Path

_ROOT = Path(__file__).resolve().parents[1]
_spec = importlib.util.spec_from_file_location(
    "ylb_reconcile",
    _ROOT / "addons" / "ylb_payment" / "scripts" / "reconcile_payment.py",
)
ylb_reconcile = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(ylb_reconcile)


def reconcile_from_data(local, gateway):
    """给 Odoo 环境/测试用的纯函数入口。"""
    return ylb_reconcile.reconcile(local, gateway)


def _demo():
    """样例：模拟本地与网关账，验证差异定位。"""
    local = [
        {"external_txn": "GW-001", "amount": "10.00", "refunded_amount": "0", "status": "success"},
        {"external_txn": "GW-002", "amount": "25.50", "refunded_amount": "0", "status": "success"},
    ]
    gateway = [
        {"external_txn": "GW-001", "amount": "10.00", "status": "success"},
        {"external_txn": "GW-002", "amount": "25.50", "status": "success"},
    ]
    r = reconcile_from_data(local, gateway)
    print(f"[对平] ok={r['ok']} 本地合计={r['local_total']} 网关合计={r['gateway_total']}")
    # 注入一笔金额不符
    gateway[1]["amount"] = "25.40"
    r2 = reconcile_from_data(local, gateway)
    print(f"[差异] ok={r2['ok']} 金额不符={r2['amount_mismatch']} 合计差异={r2['diff_total']}")


def main(argv):
    if "--demo" in argv:
        _demo()
        return 0
    print(__doc__)
    print("落地调用（在 Odoo 环境）：")
    print("  1. 通过支付服务商对账 API 拉当日网关账单 → gateway_bill")
    print("  2. 查当日 ylb.payment（status in success/refunded）→ local_payments")
    print("  3. reconcile_from_data(local_payments, gateway_bill)")
    print("  4. ok=False 时，local_only/gateway_only/amount_mismatch 进人工队列表")
    print("  5. 连续 7 天 ok=True 方可通过 M4 门禁（见 22 号方案）")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
