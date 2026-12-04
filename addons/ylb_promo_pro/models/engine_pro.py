"""复杂促销引擎纯逻辑（P6 WP-6.2，依据 18-P6施工卡）。

复用 P2 的分摊底座（money.allocate_discount 最大余数法），不重复造轮子。
在基础促销之上加三类规则 + 叠加优先级与互斥 + 退单可追溯回退。

硬停止点（TC-6.2.2）：分摊不可追溯 → 返工。所以每笔优惠仍按行写
{rule_type, rule_id, line_index, amount}，与 P2 ylb_promo.engine.discounts 格式一致。

设计铁律：
    1. 金额守恒：订单应付 = 行小计 - 优惠，分摊之和严格等于优惠合计。
    2. 叠加确定：规则按优先级排序；互斥组内只生效优先级最高的一条，结果可解释。
    3. 退单可回退：按行比例回退，红冲可追踪。
"""

import sys
from decimal import Decimal
from pathlib import Path

_MONEY_DIR = Path(__file__).resolve().parents[2] / "ylb_base" / "models"
if str(_MONEY_DIR) not in sys.path:
    sys.path.insert(0, str(_MONEY_DIR))
import money  # noqa: E402

ZERO = money.ZERO

# 规则优先级（数字越小越先应用）。互斥组内只取优先级最高（最小）的一条命中。
RULE_PRIORITY = {
    "member_price": 10,
    "second_half": 20,   # 第二件半价
    "time_window": 30,   # 时段促销
    "weight_special": 40,  # 称重特价
    "full_reduction": 50,
    "discount": 60,
}


def _line_amount(line):
    return money.multiply(line["price_unit"], line["qty"])


def _allocate(total_discount, line_amounts):
    """按行金额比例分摊（复用 P2 底座），返回与行等长的 Decimal 列表。"""
    return money.allocate_discount(total_discount, line_amounts)


def _details(rule_type, rule_id, allocations, line_count):
    return [
        {
            "rule_type": rule_type,
            "rule_id": rule_id,
            "line_index": i,
            "amount": allocations[i],
        }
        for i in range(line_count)
        if allocations[i] > ZERO
    ]


# ---- 三类新规则（各自返回 按行明细, 优惠总额）----
def apply_second_half(lines, product_ids):
    """第二件半价：指定商品第 2、4、6... 件半价。

    qty 支持整数与小数重量；半价件数 = floor(qty / 2)，按每行平均价折算优惠。
    """
    details, line_amounts = [], []
    for i, line in enumerate(lines):
        amt = _line_amount(line)
        line_amounts.append(amt)
        if line["product_id"] not in product_ids:
            continue
        qty = money.to_decimal(line["qty"])
        half_units = int(qty // 2)  # 第2、4...件
        if half_units <= 0:
            continue
        avg_price = money.to_decimal(line["price_unit"])
        # 第二件半价：每个半价件省 0.5×单价（不是免费）
        saved = money.quantize(avg_price * Decimal("0.5") * half_units)
        if saved > ZERO:
            details.append({
                "rule_type": "second_half", "rule_id": "second_half",
                "line_index": i, "amount": saved,
            })
    return details, money.add(*[d["amount"] for d in details]) if details else ZERO


def apply_time_window(lines, rate, active):
    """时段促销：active 为真时，整单按 (1-rate) 折扣，按行分摊。"""
    if not active:
        return [], ZERO
    rate_d = money.to_decimal(rate)
    if not (ZERO < rate_d < money.to_decimal("1")):
        return [], ZERO
    line_amounts = [_line_amount(line) for line in lines]
    subtotal = money.add(*line_amounts) if line_amounts else ZERO
    total = money.quantize(subtotal * (money.to_decimal("1") - rate_d))
    if total <= ZERO:
        return [], ZERO
    alloc = _allocate(total, line_amounts)
    return _details("time_window", "time_window", alloc, len(lines)), total


def apply_weight_special(lines, product_ids, special_price):
    """称重特价：指定称重商品按特价重算，节省额作为该行优惠。"""
    details = []
    for i, line in enumerate(lines):
        if line["product_id"] not in product_ids:
            continue
        original = _line_amount(line)
        special = money.multiply(special_price, line["qty"])
        saved = money.quantize(original - special)
        if saved > ZERO:
            details.append({
                "rule_type": "weight_special", "rule_id": "weight_special",
                "line_index": i, "amount": saved,
            })
    return details, money.add(*[d["amount"] for d in details]) if details else ZERO


def resolve_priority(rule_results, mutual_groups):
    """叠加优先级 + 互斥（TC-6.2.2）。

    Args:
        rule_results: [{rule_type, rule_id, details, amount}, ...] 各规则命中结果。
        mutual_groups: [[rule_type...], ...] 互斥组；同组内只保留优先级最高的一条。

    Returns:
        dict: {active: [保留的规则], excluded: [{rule_type, reason}...]}
    """
    excluded = []
    kept = {}
    for group in (mutual_groups or []):
        group_hits = [r for r in rule_results if r["rule_type"] in group]
        if len(group_hits) > 1:
            winner = min(group_hits, key=lambda r: RULE_PRIORITY.get(r["rule_type"], 999))
            for r in group_hits:
                if r is not winner:
                    excluded.append({
                        "rule_type": r["rule_type"],
                        "reason": "与 %s 互斥，优先级更低" % winner["rule_type"],
                    })
            for r in group_hits:
                kept[id(r)] = r is winner
    active = [r for r in rule_results if kept.get(id(r), True)]
    return {"active": active, "excluded": excluded}


def calculate_pro(lines, rules, mutual_groups=None):
    """复杂促销统一计算入口。

    Args:
        lines: [{product_id, qty, price_unit}, ...]（原价行）。
        rules: [
            {type: "second_half", product_ids: [...]},
            {type: "time_window", rate: "0.9", active: True},
            {type: "weight_special", product_ids: [...], special_price: "3.5"},
        ]
        mutual_groups: [[type...], ...] 互斥组。
    Returns:
        dict: {line_subtotal, discounts(按行), total_discount, payable,
               active_rules, excluded, conservation}
    """
    line_amounts = [_line_amount(line) for line in lines]
    subtotal = money.add(*line_amounts) if line_amounts else ZERO

    results = []
    for rule in (rules or []):
        rtype = rule["type"]
        if rtype == "second_half":
            d, amt = apply_second_half(lines, set(rule.get("product_ids", [])))
        elif rtype == "time_window":
            d, amt = apply_time_window(lines, rule.get("rate", "0"), rule.get("active", False))
        elif rtype == "weight_special":
            d, amt = apply_weight_special(
                lines, set(rule.get("product_ids", [])), rule.get("special_price", ZERO)
            )
        else:
            raise ValueError("未知复杂促销规则类型: %s" % rtype)
        if amt > ZERO:
            results.append({
                "rule_type": rtype, "rule_id": rtype,
                "details": d, "amount": amt,
            })

    resolved = resolve_priority(results, mutual_groups)
    discounts = []
    for r in resolved["active"]:
        discounts.extend(r["details"])

    total_discount = money.add(*[d["amount"] for d in discounts]) if discounts else ZERO
    # 优惠不得超过小计：超额说明规则配置冲突，明确报错，不静默截断（不可静默失败）
    if total_discount > subtotal:
        raise ValueError(
            "优惠合计 %s 超过行小计 %s，规则叠加冲突，请检查互斥配置"
            % (total_discount, subtotal)
        )
    payable = money.subtract(subtotal, total_discount)
    result = {
        "line_subtotal": subtotal,
        "discounts": discounts,
        "total_discount": total_discount,
        "payable": payable,
        "active_rules": [r["rule_type"] for r in resolved["active"]],
        "excluded": resolved["excluded"],
    }
    ok, _ = verify_conservation(result)
    result["conservation"] = ok
    return result


def verify_conservation(result):
    """金额守恒硬门禁：分摊之和 = 优惠合计，应付 = 行小计 - 优惠。"""
    by_line = {}
    for d in result["discounts"]:
        by_line[d["line_index"]] = by_line.get(d["line_index"], ZERO) + d["amount"]
    alloc_sum = money.add(*by_line.values()) if by_line else ZERO
    expected_payable = money.subtract(result["line_subtotal"], result["total_discount"])
    ok = alloc_sum == result["total_discount"] and result["payable"] == expected_payable
    return ok, {"alloc_sum": alloc_sum, "total_discount": result["total_discount"],
                "payable": result["payable"], "expected_payable": expected_payable}


def refund_allocate(discounts, refund_line_index):
    """退单按行回退优惠（TC-6.2.3）：该行所有规则优惠之和，可追踪。"""
    return money.add(
        *[d["amount"] for d in discounts if d["line_index"] == refund_line_index]
    )
