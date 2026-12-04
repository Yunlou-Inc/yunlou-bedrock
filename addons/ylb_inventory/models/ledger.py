"""库存台账纯逻辑：不依赖 Odoo，可在 CI 中直接单测。

第二个硬停止点（库存对账差异非 0 → 不进促销）的技术地基，
也是商城统一库存服务 stock_service 的 POS 侧原型（见 24-统一库存一致性方案）。

铁律：
    1. 服务端权威：扣减量服务端算，不超卖（库存不为负）。
    2. 幂等：同一幂等键重复扣减只生效一次（防重复提交）。
    3. 每次变动写流水，账面 = 流水累计（对账差异必须为 0）。
    4. 锁库存 + TTL（商城预留）：reserve 锁 N 分钟，超时 release 回可用。

数量用 Decimal（称重商品可能是小数重量，见 11 号一致性约束 5）。
"""

from decimal import Decimal

import sys as _sys
from pathlib import Path as _Path

_MONEY_DIR = _Path(__file__).resolve().parents[2] / "ylb_base" / "models"
if str(_MONEY_DIR) not in _sys.path:
    _sys.path.insert(0, str(_MONEY_DIR))
import money  # noqa: E402

ZERO = Decimal("0")


def to_qty(value):
    return money.to_decimal(value)


def deduct(on_hand, locked, txns, qty, idempotency_key, ref=""):
    """权威扣减（幂等、防超卖）。

    可用量 = on_hand - locked。扣减后 on_hand 减少。

    Returns:
        (新on_hand, 新流水列表, 是否复用)
    Raises:
        ValueError: 可用库存不足。
    """
    qty = to_qty(qty)
    if any(t.get("idempotency_key") == idempotency_key for t in txns):
        return to_qty(on_hand), list(txns), True
    available = to_qty(on_hand) - to_qty(locked)
    if qty <= ZERO:
        raise ValueError("扣减量必须大于 0")
    if available < qty:
        raise ValueError(f"可用库存不足：可用 {available}，需扣 {qty}")
    new_on_hand = money.quantize(to_qty(on_hand) - qty)
    txn = {
        "type": "deduct",
        "qty": -qty,
        "idempotency_key": idempotency_key,
        "ref": ref,
        "on_hand_after": new_on_hand,
    }
    return new_on_hand, list(txns) + [txn], False


def receive(on_hand, qty, ref=""):
    """采购入库（增加库存并写流水）。

    Returns:
        (新on_hand, 流水dict)
    """
    qty = to_qty(qty)
    if qty <= ZERO:
        raise ValueError("入库量必须大于 0")
    new_on_hand = money.quantize(to_qty(on_hand) + qty)
    return new_on_hand, {
        "type": "receive",
        "qty": qty,
        "idempotency_key": "",
        "ref": ref,
        "on_hand_after": new_on_hand,
    }


def adjust(on_hand, actual, ref=""):
    """盘点调账：账面调到实盘数，差额写流水（留痕）。

    Returns:
        (新on_hand, 流水dict 或 None 若无差异)
    """
    actual = to_qty(actual)
    diff = money.quantize(actual - to_qty(on_hand))
    if diff == ZERO:
        return to_qty(on_hand), None
    return actual, {
        "type": "adjust",
        "qty": diff,
        "idempotency_key": "",
        "ref": ref,
        "on_hand_after": actual,
    }


def reserve(on_hand, locked, qty, idempotency_key, ttl_expire, ref=""):
    """锁库存（商城预留）：锁定时 available 减少，不实际扣 on_hand。

    Returns:
        (新locked, 新流水列表, 是否复用)
    """
    qty = to_qty(qty)
    # 判重由调用方负责（幂等键唯一约束兜底），本函数只做纯计算
    available = to_qty(on_hand) - to_qty(locked)
    if qty <= ZERO:
        raise ValueError("锁定量必须大于 0")
    if available < qty:
        raise ValueError(f"可用库存不足：可用 {available}，需锁 {qty}")
    new_locked = money.quantize(to_qty(locked) + qty)
    txn = {
        "type": "reserve",
        "qty": ZERO,  # 锁不改变 on_hand
        "locked_delta": qty,
        "idempotency_key": idempotency_key,
        "ref": ref,
        "ttl_expire": ttl_expire,
        "on_hand_after": to_qty(on_hand),
    }
    return new_locked, txn


def release(locked, qty, ref=""):
    """释放锁（超时/取消）：locked 减少，回到可用。"""
    qty = to_qty(qty)
    if qty > to_qty(locked):
        raise ValueError("释放量不得超过已锁定量")
    new_locked = money.quantize(to_qty(locked) - qty)
    return new_locked, {
        "type": "release",
        "qty": ZERO,
        "locked_delta": -qty,
        "idempotency_key": "",
        "ref": ref,
        "on_hand_after": ZERO,
    }


def available(on_hand, locked):
    """可用量 = 在库 - 锁定（POS 售卖判断的就是这个）。"""
    return money.quantize(to_qty(on_hand) - to_qty(locked))


def reconcile(initial_on_hand, txns):
    """库存对账（硬门禁）：initial + Σqty 应等于账面 on_hand。

    注意：reserve/release 的 qty 为 0（锁不改变在库），只影响 locked，
    所以对账只累加变动在库的流水（receive/deduct/adjust）。
    """
    expected = to_qty(initial_on_hand)
    for t in txns:
        expected += to_qty(t.get("qty", ZERO))
    return money.quantize(expected)


def verify_reconcile(actual_on_hand, expected_on_hand):
    """返回是否对平及差异。"""
    diff = money.quantize(to_qty(actual_on_hand) - to_qty(expected_on_hand))
    return diff == ZERO, diff
