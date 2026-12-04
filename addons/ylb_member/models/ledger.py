"""储值账本纯逻辑：不依赖 Odoo，可在 CI 中直接单测。

这是一票否决项（余额对不平项目停）的技术地基（见 21-数据迁移方案、23-储值资金合规方案）。

铁律：
    1. 余额变动必须写流水，禁止直接改 balance 不留痕（11 号一致性约束 3）。
    2. 幂等：同一幂等键重复扣款只生效一次（10 号接口设计原则 2）。
    3. 不透支：抵扣额不得超过可用余额。
    4. 退款原路回冲：每笔消费退款对应唯一回冲，不可重复回冲（23 号 3.3）。
    5. 全程 Decimal，禁止 float（11 号一致性约束 5）。

本模块只做"账本计算"，不碰数据库。Odoo 模型层（stored_value.py / member_txn.py）
负责持久化，调用本模块得到 (新余额, 流水列表) 后在同一事务写入。

流水类型（type）：
    migrate       迁移导入
    recharge      充值
    consume       消费抵扣
    refund_reverse 退款回冲
"""

from decimal import Decimal

# 说明：为了让本文件既能在 Odoo 内被 import、又能在 CI 纯 Python 单测，
# 金额工具用相对路径兜底加载 ylb_base/models/money.py（纯模块，无 Odoo 依赖）。
import sys as _sys
from pathlib import Path as _Path

_MONEY_DIR = _Path(__file__).resolve().parents[2] / "ylb_base" / "models"
if str(_MONEY_DIR) not in _sys.path:
    _sys.path.insert(0, str(_MONEY_DIR))
import money  # noqa: E402

ZERO = Decimal("0")


def apply_changes(balance, txns, new_txn):
    """在账本上应用一笔变动，返回 (新余额, 含新流水的流水列表)。

    通用入口：所有变动都走这里，保证"余额变动必写流水"。

    Args:
        balance: 当前余额（任意可转 Decimal 的值）。
        new_txn: dict，含 type / amount / idempotency_key / channel / ref 等。
                 amount 为带符号变动额（充值/回冲为正，消费为负）。
    Returns:
        (Decimal 新余额, list 流水)
    Raises:
        ValueError: 余额不足、金额非正等违规。
    """
    current = money.to_decimal(balance)
    amount = money.to_decimal(new_txn["amount"])
    new_balance = money.quantize(current + amount)
    if new_balance < ZERO:
        raise ValueError("余额不足：抵扣额不得超过可用余额")
    txn = dict(new_txn)
    txn["amount"] = money.quantize(amount)
    txn["balance_after"] = new_balance
    return new_balance, list(txns) + [txn]


def deduct(balance, txns, amount, idempotency_key, channel="pos", ref=""):
    """消费抵扣（幂等）。

    Returns:
        (新余额, 流水列表, 是否复用已有流水)
        若幂等键已存在，直接返回原余额与流水，变动额记 0，reused=True。
    """
    amount = money.quantize(amount)
    for t in txns:
        if t.get("idempotency_key") == idempotency_key:
            return money.to_decimal(balance), list(txns), True
    if amount <= ZERO:
        raise ValueError("抵扣额必须大于 0")

    return (
        *apply_changes(
            balance,
            txns,
            {
                "type": "consume",
                "amount": -amount,
                "idempotency_key": idempotency_key,
                "channel": channel,
                "ref": ref,
            },
        ),
        False,
    )


def recharge(balance, txns, amount, idempotency_key, channel="pos", ref=""):
    """充值（幂等）。"""
    amount = money.quantize(amount)
    for t in txns:
        if t.get("idempotency_key") == idempotency_key:
            return money.to_decimal(balance), list(txns), True
    if amount <= ZERO:
        raise ValueError("充值额必须大于 0")
    return (
        *apply_changes(
            balance,
            txns,
            {
                "type": "recharge",
                "amount": amount,
                "idempotency_key": idempotency_key,
                "channel": channel,
                "ref": ref,
            },
        ),
        False,
    )


def refund_reverse(balance, txns, consume_key, channel="pos", ref=""):
    """退款回冲：把某笔消费原路退回余额（不可重复回冲）。

    Args:
        consume_key: 原消费流水的幂等键，用于定位要回冲的消费。
    Returns:
        (新余额, 流水列表, 是否复用已有回冲)
    """
    # 已回冲过则直接返回（防重复回冲）
    for t in txns:
        if t.get("type") == "refund_reverse" and t.get("ref") == consume_key:
            return money.to_decimal(balance), list(txns), True

    consume = None
    for t in txns:
        if t.get("type") == "consume" and t.get("idempotency_key") == consume_key:
            consume = t
            break
    if consume is None:
        raise ValueError(f"找不到原消费流水：{consume_key}")

    amount = abs(money.to_decimal(consume["amount"]))
    return (
        *apply_changes(
            balance,
            txns,
            {
                "type": "refund_reverse",
                "amount": amount,
                "idempotency_key": f"rev:{consume_key}",
                "channel": channel,
                "ref": consume_key,
            },
        ),
        False,
    )


def balance_from_txns(initial, txns):
    """用流水重算余额（对账用）：initial + Σamount 应等于账本 balance。"""
    total = money.to_decimal(initial)
    for t in txns:
        total += money.to_decimal(t["amount"])
    return money.quantize(total)
