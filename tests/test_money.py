"""金额纪律单测（CI 必跑）。

验证 11-数据模型.md 一致性约束 5：金额用 Decimal、禁 float 误差、
优惠按行分摊且分摊之和严格等于优惠总额。
"""

import sys
from decimal import Decimal
from pathlib import Path

import pytest

# 把 ylb_base 的 money.py 作为纯模块加载（不触发 Odoo 包导入）
MONEY_PATH = Path(__file__).resolve().parents[1] / "addons" / "ylb_base" / "models" / "money.py"
sys.path.insert(0, str(MONEY_PATH.parent))
import money  # noqa: E402


def test_float_no_precision_error():
    """float 0.1 不能直接进 Decimal；经 str 转换后必须精确。"""
    assert money.to_decimal(0.1) == Decimal("0.1")
    # 直接 Decimal(0.1) 会得到带尾数的值（0.1000000000000000055...），我们的实现避免了它
    assert money.to_decimal(0.1) != Decimal(0.1)


def test_quantize_half_up():
    """四舍五入用 ROUND_HALF_UP，符合财务习惯。"""
    assert money.quantize("1.005") == Decimal("1.01")
    assert money.quantize("2.345") == Decimal("2.35")
    assert money.quantize("0.1") == Decimal("0.10")


def test_add_subtract_multiply():
    assert money.add("0.1", "0.2") == Decimal("0.30")
    assert money.subtract("10", "3.33") == Decimal("6.67")
    assert money.multiply("2.5", "3") == Decimal("7.50")


def test_allocate_discount_sum_exact():
    """分摊之和必须严格等于优惠总额——差一分都不行。"""
    amounts = ["0.10", "0.10", "0.10"]
    allocated = money.allocate_discount("0.05", amounts)
    assert sum(allocated) == Decimal("0.05")
    assert all(isinstance(x, Decimal) for x in allocated)


def test_allocate_discount_max_remainder():
    """最大余数法：0.05 优惠按三等分行分摊 → 0.02/0.02/0.01。"""
    allocated = money.allocate_discount("0.05", ["0.10", "0.10", "0.10"])
    assert sorted(allocated, reverse=True) == [
        Decimal("0.02"), Decimal("0.02"), Decimal("0.01")
    ]


def test_allocate_discount_zero_base():
    """金额为 0 时不除零，返回全 0。"""
    assert money.allocate_discount("0.05", ["0", "0"]) == [Decimal("0"), Decimal("0")]


def test_odoo_boundary_roundtrip():
    """Odoo 字段边界转换：落库转 float，读回转 Decimal。"""
    odoo_value = money.to_odoo("3.33")
    assert isinstance(odoo_value, float)
    assert money.from_odoo(odoo_value) == Decimal("3.33")


def test_no_float_in_calculation():
    """核心计算函数返回值均为 Decimal，不是 float。"""
    assert isinstance(money.add("1", "2"), Decimal)
    assert isinstance(money.multiply("1.5", "2"), Decimal)
