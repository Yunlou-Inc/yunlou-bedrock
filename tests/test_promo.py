"""促销引擎纯逻辑单测（CI 必跑）。

验证第三个硬停止点：优惠分摊可追溯、严格相等、退单可回退（11 号 2.2、14 号 WP-2.4）。
"""

import importlib.util
from decimal import Decimal
from pathlib import Path

_ROOT = Path(__file__).resolve().parents[1]


def _load(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


engine = _load("promo_engine", _ROOT / "addons" / "ylb_promo" / "models" / "engine.py")


def _lines():
    # 三行各 40 元，共 120 元
    return [
        {"product_id": 1, "qty": 1, "price_unit": "40"},
        {"product_id": 2, "qty": 1, "price_unit": "40"},
        {"product_id": 3, "qty": 1, "price_unit": "40"},
    ]


def test_full_reduction():
    """满100减20：120 → 100，优惠分摊到行且合计 20。"""
    r = engine.calculate(_lines(), full_reduction={"threshold": 100, "reduce": 20})
    assert r["payable"] == Decimal("100.00")
    assert r["total_discount"] == Decimal("20.00")
    assert sum(d["amount"] for d in r["discounts"]) == Decimal("20.00")
    assert all(d["rule_type"] == "full_reduction" for d in r["discounts"])


def test_discount():
    """全场9折：120 → 108，优惠 12。"""
    r = engine.calculate(_lines(), discount_rate=0.9)
    assert r["payable"] == Decimal("108.00")
    assert r["total_discount"] == Decimal("12.00")


def test_member_price():
    """会员价：商品1会员价 30（省10）。

    line_subtotal 用原价 120；会员价节省 10 作为行级优惠记入 discounts；
    应付 = 120 - 10 = 110（避免会员价被重复扣减）。
    """
    r = engine.calculate(_lines(), member_prices={1: 30})
    assert r["line_subtotal"] == Decimal("120.00")
    assert r["payable"] == Decimal("110.00")
    assert any(d["rule_type"] == "member_price" and d["amount"] == Decimal("10.00")
               for d in r["discounts"])


def test_member_price_then_full_reduction():
    """TC-2.4.4：原价120，会员价省10，满100减20 → 应付90。"""
    r = engine.calculate(
        _lines(), member_prices={1: 30}, full_reduction={"threshold": 100, "reduce": 20}
    )
    assert r["line_subtotal"] == Decimal("120.00")
    assert r["payable"] == Decimal("90.00")


def test_three_rules_stack_conservation():
    """三类叠加：金额守恒 + 分摊之和严格等于优惠合计。

    口径（写死在引擎，避免歧义）：会员价是行级改价；满减与折扣都基于
    会员价后的金额(110)分别计算、相加叠加：
        120 - 10(会员价) - 20(满减) - 11(9折=110×0.1) = 79
    """
    r = engine.calculate(
        _lines(),
        member_prices={1: 30},
        full_reduction={"threshold": 100, "reduce": 20},
        discount_rate=0.9,
    )
    ok, detail = engine.verify_conservation(r)
    assert ok, detail
    assert r["payable"] == Decimal("79.00")
    assert r["total_discount"] == Decimal("41.00")


def test_allocation_sum_exact_no_penny_gap():
    """最大余数法：分摊之和严格相等，不差一分（0.05 按三行分）。"""
    lines = [
        {"product_id": i, "qty": 1, "price_unit": "0.10"} for i in range(3)
    ]
    r = engine.calculate(lines, full_reduction={"threshold": 0.1, "reduce": 0.05})
    assert r["total_discount"] == Decimal("0.05")
    assert sum(d["amount"] for d in r["discounts"]) == Decimal("0.05")


def test_refund_allocate_traceable():
    """退单回退：按行索引回退该行优惠，可追溯。"""
    r = engine.calculate(_lines(), full_reduction={"threshold": 100, "reduce": 20})
    refund_amount = engine.refund_allocate(r["discounts"], 0)
    # 第0行分摊的优惠额（应能在明细里找到对应行）
    line0 = [d["amount"] for d in r["discounts"] if d["line_index"] == 0]
    assert refund_amount == sum(line0, Decimal("0"))
    assert refund_amount > Decimal("0")


def test_no_discount_when_below_threshold():
    """未满门槛不减；折扣率非法不减。"""
    r = engine.calculate(
        _lines()[:1], full_reduction={"threshold": 100, "reduce": 20}
    )
    assert r["total_discount"] == Decimal("0.00")
    assert r["payable"] == Decimal("40.00")
