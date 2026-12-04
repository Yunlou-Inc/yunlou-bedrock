"""支付对账纯逻辑（TC-3.2.5）：按 external_txn 比对网关账单 vs 本地支付记录。

依据 22-对账与资金核验方案：差异进人工队列，不允许自动抹平。
本模块不依赖 Odoo，可在 CI 中直接单测；Odoo 侧脚本负责拉网关账单喂进来。

比对口径：
    - 本地成功支付：status in (success, refunded)，金额 = amount - refunded_amount。
    - 网关账单：每条含 external_txn / amount / status。
    - 三类差异：本地有网关无（掉单嫌疑）、网关有本地无（漏单）、金额不符（短款）。
"""

import sys as _sys
from decimal import Decimal
from pathlib import Path as _Path

_MONEY_DIR = _Path(__file__).resolve().parents[2] / "ylb_base" / "models"
if str(_MONEY_DIR) not in _sys.path:
    _sys.path.insert(0, str(_MONEY_DIR))
import money  # noqa: E402


def _index_local(local_payments):
    """本地支付记录按 external_txn 建索引，金额取净额。"""
    idx = {}
    for p in local_payments:
        txn = p.get("external_txn") or ""
        if not txn or p.get("status") not in ("success", "refunded"):
            continue
        net = money.quantize(
            money.to_decimal(p["amount"]) - money.to_decimal(p.get("refunded_amount", 0))
        )
        idx[txn] = net
    return idx


def _index_gateway(gateway_bill):
    """网关账单按 external_txn 建索引，只取成功交易。"""
    idx = {}
    for t in gateway_bill:
        txn = t.get("external_txn") or ""
        status = str(t.get("status", "")).lower()
        if not txn or status not in ("success", "paid", "successful"):
            continue
        idx[txn] = money.quantize(t["amount"])
    return idx


def reconcile(local_payments, gateway_bill):
    """对账主入口。

    Args:
        local_payments: [{external_txn, amount, refunded_amount, status}, ...]
        gateway_bill: [{external_txn, amount, status}, ...]

    Returns:
        dict: {
            ok: 是否对平（差异为 0），
            local_only: [txn...] 本地有网关无,
            gateway_only: [txn...] 网关有本地无,
            amount_mismatch: [{txn, local, gateway, diff}...],
            local_total, gateway_total, diff_total,
        }
    """
    local = _index_local(local_payments)
    gateway = _index_gateway(gateway_bill)

    local_only = sorted(set(local) - set(gateway))
    gateway_only = sorted(set(gateway) - set(local))
    amount_mismatch = []
    for txn in sorted(set(local) & set(gateway)):
        if local[txn] != gateway[txn]:
            amount_mismatch.append({
                "txn": txn,
                "local": local[txn],
                "gateway": gateway[txn],
                "diff": money.quantize(gateway[txn] - local[txn]),
            })

    local_total = money.add(*local.values()) if local else money.ZERO
    gateway_total = money.add(*gateway.values()) if gateway else money.ZERO
    ok = not local_only and not gateway_only and not amount_mismatch
    return {
        "ok": ok,
        "local_only": local_only,
        "gateway_only": gateway_only,
        "amount_mismatch": amount_mismatch,
        "local_total": local_total,
        "gateway_total": gateway_total,
        "diff_total": money.quantize(gateway_total - local_total),
    }


def mark_reconciled(payment, gateway_txn_set):
    """给单笔支付打 reconciled 标记（供持久化层写回）。

    Returns:
        bool: 是否已在网关账单中找到（找到才标记已对账）。
    """
    return payment.get("external_txn") in gateway_txn_set
