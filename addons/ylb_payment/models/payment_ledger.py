"""支付状态机纯逻辑：不依赖 Odoo、不碰资金池，可在 CI 中直接单测。

依据 15-P3施工卡 WP-3.2（TC-3.2.2~3.2.6）、10 号接口设计原则：
    - 合规红线：走持牌网关，不自建资金池，本模块只管"状态与留痕"，不碰钱。
    - TC-3.2.3 铁律：支付成功才落单；支付失败不落单；重复回调不重复落单。
    - TC-3.2.4：超时查单，状态不明挂人工，不自动落单。
    - TC-3.2.6：退款闭环，原路退回，写退款流水，与红冲联动。

状态机（payment.status）：
    pending（待支付）→ success（成功，可落单）/ failed（失败，不落单）
    pending → unknown（超时未明，挂人工）→ 查单后 success/failed
    success → refunded（退款）

幂等：同一 external_txn（网关流水）或 out_trade_no（本地单号）重复回调只生效一次。
金额全程 Decimal。
"""

import sys as _sys
from decimal import Decimal
from pathlib import Path as _Path

_MONEY_DIR = _Path(__file__).resolve().parents[2] / "ylb_base" / "models"
if str(_MONEY_DIR) not in _sys.path:
    _sys.path.insert(0, str(_MONEY_DIR))
import money  # noqa: E402

ZERO = money.ZERO

# 合法状态与扭转表
STATUS_PENDING = "pending"
STATUS_SUCCESS = "success"
STATUS_FAILED = "failed"
STATUS_UNKNOWN = "unknown"
STATUS_REFUNDED = "refunded"

# 允许的状态扭转（防乱跳：failed 不能直接→success，必须重开新单）
_TRANSITIONS = {
    STATUS_PENDING: {STATUS_SUCCESS, STATUS_FAILED, STATUS_UNKNOWN},
    STATUS_UNKNOWN: {STATUS_SUCCESS, STATUS_FAILED},
    STATUS_SUCCESS: {STATUS_REFUNDED},
    STATUS_FAILED: set(),
    STATUS_REFUNDED: set(),
}


def new_payment(out_trade_no, amount, method="wechat"):
    """创建一笔待支付记录（纯数据）。"""
    return {
        "out_trade_no": out_trade_no,
        "external_txn": "",
        "amount": money.quantize(amount),
        "method": method,
        "status": STATUS_PENDING,
        "refunded_amount": ZERO,
        "idempotency_key": out_trade_no,
    }


def can_transition(current, target):
    """状态扭转是否合法。"""
    return target in _TRANSITIONS.get(current, set())


def on_callback(payment, external_txn, result, paid_amount=None):
    """处理支付回调（TC-3.2.3，幂等 + 成功才落单）。

    Args:
        payment: dict（new_payment 的结构，会被复制后返回新状态）。
        external_txn: 网关流水号。
        result: "success" / "failed" —— 网关回调结果（已验签后传入）。
        paid_amount: 实付金额（可选，用于校验金额一致）。

    Returns:
        (新payment dict, dict 决策)
        决策含：order_allowed（是否可落单）、reused（是否重复回调）、reason。

    Raises:
        ValueError: 状态扭转非法或金额不符。
    """
    p = dict(payment)
    decision = {"order_allowed": False, "reused": False, "reason": ""}

    target = STATUS_SUCCESS if result == "success" else STATUS_FAILED

    # 幂等：同一外部流水已处理过
    if p.get("external_txn") == external_txn and p["status"] in (
        STATUS_SUCCESS, STATUS_FAILED, STATUS_REFUNDED
    ):
        # 结果一致 → 复用原结果，不重复落单
        if p["status"] == target or p["status"] == STATUS_REFUNDED:
            decision["reused"] = True
            decision["reason"] = "重复回调，已处理"
            decision["order_allowed"] = p["status"] == STATUS_SUCCESS
            return p, decision
        # 结果矛盾（如先 failed 后 success）→ 拦截，防状态乱跳/异常回调
        raise ValueError(
            f"回调结果矛盾：该流水已为 {p['status']}，却收到 {result}"
        )

    if not can_transition(p["status"], target):
        raise ValueError(
            f"非法状态扭转：{p['status']} → {target}（失败单需重开新单）"
        )

    # 金额校验：实付必须等于订单应付（防短款）
    if paid_amount is not None:
        if money.quantize(paid_amount) != p["amount"]:
            raise ValueError(
                f"支付金额不符：应付 {p['amount']}，实付 {money.quantize(paid_amount)}"
            )

    p["external_txn"] = external_txn
    p["status"] = target
    if target == STATUS_SUCCESS:
        # 铁律：只有支付成功才允许落单
        decision["order_allowed"] = True
        decision["reason"] = "支付成功，可落单"
    else:
        decision["order_allowed"] = False
        decision["reason"] = "支付失败，禁止落单"
    return p, decision


def on_timeout(payment):
    """超时未收到回调（TC-3.2.4）：转 unknown 挂人工，绝不自动落单。"""
    p = dict(payment)
    if p["status"] != STATUS_PENDING:
        return p, {"order_allowed": False, "manual_queue": False}
    p["status"] = STATUS_UNKNOWN
    return p, {"order_allowed": False, "manual_queue": True, "reason": "超时未明，挂人工查单"}


def on_query_result(payment, result, external_txn=""):
    """查单结果回写（TC-3.2.4）：unknown → success/failed，找回真实结果。"""
    p = dict(payment)
    if p["status"] != STATUS_UNKNOWN:
        return p, {"order_allowed": False, "changed": False}
    target = STATUS_SUCCESS if result == "success" else STATUS_FAILED
    if not can_transition(p["status"], target):
        raise ValueError(f"非法查单扭转：{p['status']} → {target}")
    p["status"] = target
    if external_txn:
        p["external_txn"] = external_txn
    return p, {
        "order_allowed": target == STATUS_SUCCESS,
        "changed": True,
        "reason": f"查单找回：{target}",
    }


def on_refund(payment, amount, refund_txn):
    """退款（TC-3.2.6）：success → refunded，支持部分退款累计。

    Returns:
        (新payment, 决策)。决策含 need_fiscal_reverse（是否需触发红冲，见 WP-3.3）。
    """
    p = dict(payment)
    if p["status"] not in (STATUS_SUCCESS, STATUS_REFUNDED):
        raise ValueError("只有支付成功的单才能退款")
    amount = money.quantize(amount)
    if amount <= ZERO:
        raise ValueError("退款额必须大于 0")
    already = money.to_decimal(p["refunded_amount"])
    if already + amount > p["amount"]:
        raise ValueError("累计退款额不得超过实付金额")
    new_refunded = money.quantize(already + amount)
    p["refunded_amount"] = new_refunded
    # 全额退款才转 refunded；部分退款保持 success
    if new_refunded == p["amount"]:
        p["status"] = STATUS_REFUNDED
    return p, {
        "ok": True,
        "refund_txn": refund_txn,
        "refunded_amount": new_refunded,
        # 与税控联动：退款成功需触发红冲（由 ylb_fiscal 处理，见 TC-3.3.3）
        "need_fiscal_reverse": True,
    }


def payment_balance(payments):
    """支付汇总（对账辅助）：成功额 - 退款额。"""
    total = ZERO
    for p in payments:
        if p["status"] in (STATUS_SUCCESS, STATUS_REFUNDED):
            total += money.to_decimal(p["amount"])
            total -= money.to_decimal(p["refunded_amount"])
    return money.quantize(total)
