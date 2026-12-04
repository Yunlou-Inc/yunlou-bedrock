"""促销引擎纯逻辑：不依赖 Odoo，可在 CI 中直接单测。

第三个硬停止点（优惠分摊不可追溯 → 不进 P3 返工）的技术地基，
也是二期复杂促销 / 退单回退的地基（11 号 2.2、14 号 WP-2.4）。

设计铁律：
    1. 可追溯：每笔优惠按行记录（rule_id / 分摊到哪行 / 金额），不记总账糊涂账。
    2. 分摊严格相等：订单级优惠按行金额比例分摊，用最大余数法，
       分摊之和必须严格等于优惠总额，不产生"差一分"（money.allocate_discount）。
    3. 叠加顺序明确：先会员价（行级）→ 再满减（订单级）→ 再折扣（订单级）。
       顺序写死在这里，避免各处算法不一致。
    4. 退单可回退：按行优惠比例回退，金额守恒（订单金额 = 行金额 - 优惠）。

金额全程 Decimal。
"""

import sys as _sys
from pathlib import Path as _Path

_MONEY_DIR = _Path(__file__).resolve().parents[2] / "ylb_base" / "models"
if str(_MONEY_DIR) not in _sys.path:
    _sys.path.insert(0, str(_MONEY_DIR))
import money  # noqa: E402

ZERO = money.ZERO


def _line_amount(line):
    """行金额 = 单价 × 数量（Decimal）。"""
    return money.multiply(line["price_unit"], line["qty"])


def apply_member_price(lines, member_prices):
    """会员价（行级优惠，最先应用）。

    Args:
        lines: [{product_id, qty, price_unit}, ...]
        member_prices: {product_id: 会员价}，0/缺失表示不设会员价。
    Returns:
        (新lines（price_unit 已按会员价替换）, 行级优惠明细list)
    """
    new_lines, discounts = [], []
    for line in lines:
        mp = money.to_decimal(member_prices.get(line["product_id"], 0))
        original = _line_amount(line)
        if mp > ZERO:
            new_line = dict(line)
            new_line["price_unit"] = mp
            saved = money.quantize(original - money.multiply(mp, line["qty"]))
            if saved > ZERO:
                discounts.append(
                    {
                        "rule_type": "member_price",
                        "rule_id": "member_price",
                        "line_index": len(new_lines),
                        "amount": saved,
                    }
                )
            new_lines.append(new_line)
        else:
            new_lines.append(dict(line))
    return new_lines, discounts


def apply_full_reduction(lines, threshold, reduce):
    """满减（订单级）：购物车满 threshold 减 reduce，按行比例分摊。

    Returns:
        (该规则的优惠明细list, 总优惠额)
    """
    subtotal = money.add(*[_line_amount(l) for l in lines]) if lines else ZERO
    threshold_d = money.to_decimal(threshold)
    reduce_d = money.to_decimal(reduce)
    if subtotal < threshold_d or reduce_d <= ZERO:
        return [], ZERO
    # 优惠不超过小计（防减成负数）
    actual = min(reduce_d, subtotal)
    line_amounts = [_line_amount(l) for l in lines]
    allocations = money.allocate_discount(actual, line_amounts)
    details = [
        {
            "rule_type": "full_reduction",
            "rule_id": "full_reduction",
            "line_index": i,
            "amount": allocations[i],
        }
        for i in range(len(lines))
        if allocations[i] > ZERO
    ]
    return details, money.quantize(actual)


def apply_discount(lines, rate):
    """折扣（订单级）：如 0.9 表示 9 折，按行比例分摊。

    Returns:
        (优惠明细list, 总优惠额)
    """
    rate_d = money.to_decimal(rate)
    if not (ZERO < rate_d < money.to_decimal("1")):
        return [], ZERO
    line_amounts = [_line_amount(l) for l in lines]
    subtotal = money.add(*line_amounts) if line_amounts else ZERO
    total_discount = money.quantize(subtotal * (money.to_decimal("1") - rate_d))
    if total_discount <= ZERO:
        return [], ZERO
    allocations = money.allocate_discount(total_discount, line_amounts)
    details = [
        {
            "rule_type": "discount",
            "rule_id": "discount",
            "line_index": i,
            "amount": allocations[i],
        }
        for i in range(len(lines))
        if allocations[i] > ZERO
    ]
    return details, total_discount


def calculate(lines, member_prices=None, full_reduction=None, discount_rate=None):
    """统一计算入口（TC-2.4.5）：聚合三类规则，返回可追溯优惠明细。

    叠加顺序（写死，保证一致）：会员价 → 满减 → 折扣。
    满减/折扣基于会员价后的金额计算（见 TC-2.4.4：先会员价再满减）。

    Args:
        lines: [{product_id, qty, price_unit}, ...]
        member_prices: {product_id: 会员价}
        full_reduction: {"threshold": x, "reduce": y} 或 None
        discount_rate: 折扣率（0-1），如 0.9

    Returns:
        dict: {
            "lines": 应用会员价后的行,
            "discounts": [{rule_type, rule_id, line_index, amount}, ...],  # 全部按行
            "line_subtotal": 行金额小计（会员价后）,
            "total_discount": 优惠合计,
            "payable": 应付,
        }
    """
    member_prices = member_prices or {}
    priced_lines, member_discounts = apply_member_price(lines, member_prices)
    discounts = list(member_discounts)

    if full_reduction:
        d, _ = apply_full_reduction(
            priced_lines, full_reduction["threshold"], full_reduction["reduce"]
        )
        discounts.extend(d)
    if discount_rate:
        d, _ = apply_discount(priced_lines, discount_rate)
        discounts.extend(d)

    # 关键：行金额小计用「原价」，会员价节省已作为 member_price 优惠记入 discounts。
    # 若这里用会员价后的 priced_lines，会与 member_price 优惠重复扣减（自校验发现的 bug）。
    # 符合 11 号一致性约束：订单金额 = 行金额之和 - 优惠分摊之和。
    line_subtotal = money.add(*[_line_amount(l) for l in lines]) if lines else ZERO
    total_discount = money.add(*[d["amount"] for d in discounts]) if discounts else ZERO
    payable = money.subtract(line_subtotal, total_discount)
    if payable < ZERO:
        payable = ZERO

    return {
        "lines": priced_lines,
        "discounts": discounts,
        "line_subtotal": line_subtotal,
        "total_discount": total_discount,
        "payable": payable,
    }


def refund_allocate(discounts, refund_line_index):
    """退单优惠回退（TC-2.4.6）：按行回退该行的优惠，金额守恒。

    Args:
        discounts: calculate 返回的 discounts（按行）。
        refund_line_index: 要退的行索引。
    Returns:
        Decimal: 应回退的优惠额（该行所有规则优惠之和）。
    """
    return money.add(
        *[d["amount"] for d in discounts if d["line_index"] == refund_line_index]
    )


def verify_conservation(result):
    """金额守恒校验（硬门禁）：应付 = 行小计 - 优惠，且分摊之和 = 优惠合计。"""
    by_line = {}
    for d in result["discounts"]:
        by_line[d["line_index"]] = by_line.get(d["line_index"], ZERO) + d["amount"]
    alloc_sum = money.add(*by_line.values()) if by_line else ZERO
    payable_ok = result["payable"] == money.subtract(
        result["line_subtotal"], result["total_discount"]
    )
    return (
        payable_ok and alloc_sum == result["total_discount"],
        {
            "payable": result["payable"],
            "expected_payable": money.subtract(
                result["line_subtotal"], result["total_discount"]
            ),
            "alloc_sum": alloc_sum,
            "total_discount": result["total_discount"],
        },
    )
