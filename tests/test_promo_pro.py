"""P6 WP-6.2 复杂促销引擎单测（CI 必跑）。

验证：第二件半价/时段/称重特价三类规则、叠加优先级与互斥、退单回退、
金额守恒硬门禁（分摊不可追溯 → 返工，此处用守恒判据守住）。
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


p = _load("engine_pro", _ROOT / "addons" / "ylb_promo_pro" / "models" / "engine_pro.py")


def _lines():
    return [
        {"product_id": "P1", "qty": 2, "price_unit": "10.00"},
        {"product_id": "P2", "qty": 1, "price_unit": "20.00"},
    ]


# ---- 第二件半价 ----
def test_second_half_one_pair():
    """买 2 件，第 2 件半价省 5.00。"""
    d, amt = p.apply_second_half(_lines(), {"P1"})
    assert amt == Decimal("5.00")
    assert d[0]["rule_type"] == "second_half"


def test_second_half_four_units():
    """买 4 件，第 2/4 件半价省 2×单价×0.5。"""
    lines = [{"product_id": "P1", "qty": 4, "price_unit": "10.00"}]
    _, amt = p.apply_second_half(lines, {"P1"})
    assert amt == Decimal("10.00")


def test_second_half_single_no_discount():
    """只买 1 件无半价。"""
    lines = [{"product_id": "P1", "qty": 1, "price_unit": "10.00"}]
    _, amt = p.apply_second_half(lines, {"P1"})
    assert amt == Decimal("0.00")


# ---- 时段促销 ----
def test_time_window_active():
    """时段 9 折：整单按行分摊。"""
    d, amt = p.apply_time_window(_lines(), "0.9", True)
    assert amt == Decimal("4.00")  # (20+20)×0.1
    assert sum(x["amount"] for x in d) == amt


def test_time_window_inactive():
    """非时段不打折。"""
    d, amt = p.apply_time_window(_lines(), "0.9", False)
    assert amt == Decimal("0.00") and d == []


# ---- 称重特价 ----
def test_weight_special():
    """称重商品按特价重算，节省按行记录。"""
    lines = [{"product_id": "W1", "qty": "1.5", "price_unit": "10.00"}]
    d, amt = p.apply_weight_special(lines, {"W1"}, "8.00")
    assert amt == Decimal("3.00")  # 15 - 12
    assert d[0]["line_index"] == 0


# ---- 叠加与互斥 ----
def test_mutual_exclusion_keeps_high_priority():
    """互斥组内只保留优先级最高的一条，排除项可解释。"""
    rules = [
        {"type": "second_half", "product_ids": ["P1"]},
        {"type": "time_window", "rate": "0.95", "active": True},
    ]
    res = p.calculate_pro(_lines(), rules, mutual_groups=[["second_half", "time_window"]])
    assert res["active_rules"] == ["second_half"]
    assert any(x["rule_type"] == "time_window" for x in res["excluded"])


def test_non_mutual_rules_stack():
    """非互斥规则叠加，结果可追溯。"""
    res = p.calculate_pro(_lines(), [
        {"type": "second_half", "product_ids": ["P1"]},
        {"type": "time_window", "rate": "0.9", "active": True},
    ])
    # 40 × 0.9 = 36 小计基准... 见守恒校验：分摊之和必须等于优惠合计
    assert res["conservation"] is True
    assert len(res["active_rules"]) == 2


def test_discount_over_subtotal_rejected():
    """优惠超过小计 → 明确报错，不静默截断成 0。"""
    lines = [{"product_id": "P1", "qty": 1, "price_unit": "10.00"}]
    rules = [
        {"type": "second_half", "product_ids": ["P1"]},  # qty1 无省
        {"type": "weight_special", "product_ids": ["P1"], "special_price": "1.00"},  # 省 9
        {"type": "time_window", "rate": "0.1", "active": True},  # 省 9
    ]
    try:
        p.calculate_pro(lines, rules)
        assert False, "优惠超限应报错"
    except ValueError as e:
        assert "超过行小计" in str(e)


# ---- 守恒与退单回退 ----
def test_conservation_holds():
    """金额守恒：应付 = 行小计 - 优惠，分摊之和 = 优惠合计。"""
    res = p.calculate_pro(_lines(), [
        {"type": "second_half", "product_ids": ["P1"]},
    ])
    ok, detail = p.verify_conservation(res)
    assert ok is True
    assert detail["alloc_sum"] == detail["total_discount"]


def test_refund_allocate_traces_line():
    """退单按行回退优惠，可追踪到具体行。"""
    res = p.calculate_pro(_lines(), [
        {"type": "second_half", "product_ids": ["P1"]},
    ])
    refund = p.refund_allocate(res["discounts"], refund_line_index=0)
    assert refund == Decimal("5.00")
    refund2 = p.refund_allocate(res["discounts"], refund_line_index=1)
    assert refund2 == Decimal("0.00")


def test_unknown_rule_rejected():
    """未知规则类型 → 明确拒绝。"""
    try:
        p.calculate_pro(_lines(), [{"type": "买一送三乱写"}])
        assert False, "未知规则应拒绝"
    except ValueError:
        pass
