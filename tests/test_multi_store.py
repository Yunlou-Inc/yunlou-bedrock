"""P6 WP-6.3 多店调拨单测（CI 必跑）。

验证：一减一增、在途清零、库存对账差异为 0、权限隔离、M6C 门禁。
依据 18-P6施工卡：库存对不平 → 不进调拨上线（停止点 3）。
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


t = _load("transfer", _ROOT / "addons" / "ylb_multi_store" / "models" / "transfer.py")


def test_full_transfer_one_dec_one_inc():
    """完整调拨：A 店减、B 店增、在途归零。"""
    led = t.TransferLedger(stock={"A": 100, "B": 10})
    led.full_transfer("P1", 30, "A", "B", ref="TR-001")
    assert led.stock["A"] == Decimal("70")
    assert led.stock["B"] == Decimal("40")
    assert led.transit_total() == Decimal("0.00")
    assert len(led.txns) == 2


def test_two_step_ship_receive():
    """分两步：先出库在途增，再入库在途清零。"""
    led = t.TransferLedger(stock={"A": 100, "B": 10})
    led.ship("P1", 30, "A", "B", ref="TR-002")
    assert led.stock["A"] == Decimal("70")
    assert led.transit["B"] == Decimal("30")
    assert led.transit_total() == Decimal("30")
    led.receive("P1", 30, "B", ref="TR-002")
    assert led.stock["B"] == Decimal("40")
    assert led.transit_total() == Decimal("0.00")


def test_ship_insufficient_stock_rejected():
    """调出店库存不足 → 拒绝（防超调）。"""
    led = t.TransferLedger(stock={"A": 5})
    try:
        led.ship("P1", 10, "A", "B")
        assert False, "库存不足应拒绝"
    except ValueError:
        pass


def test_receive_more_than_transit_rejected():
    """入库超过在途 → 拒绝（防凭空增库存）。"""
    led = t.TransferLedger(stock={"A": 100})
    led.ship("P1", 10, "A", "B")
    try:
        led.receive("P1", 20, "B")
        assert False, "超在途入库应拒绝"
    except ValueError:
        pass


def test_stock_reconcile_zero_diff():
    """各店账面 = 期初 + 净变动，差异为 0。"""
    led = t.TransferLedger(stock={"A": 100, "B": 10})
    led.full_transfer("P1", 30, "A", "B")  # A=70, B=40，流水 2 条
    res = led.verify_stock(led.txns, {"A": 100, "B": 10})
    assert res["ok"] is True
    assert all(d == Decimal("0.00") for d in res["diffs"].values())


def test_stock_reconcile_detects_diff():
    """库存被改乱 → 对账差异非零，可定位到店。"""
    led = t.TransferLedger(stock={"A": 100, "B": 10})
    led.full_transfer("P1", 30, "A", "B")  # A 应为 70
    led.stock["A"] = Decimal("60")  # 账面被改乱，少 10
    res = led.verify_stock(led.txns, {"A": 100, "B": 10})
    assert res["ok"] is False
    assert res["diffs"]["A"] == Decimal("-10.00")


def test_permission_isolation():
    """店长只看本店，总部可跨店。"""
    assert t.can_view("A", "A", "店长") is True
    assert t.can_view("A", "B", "店长") is False
    assert t.can_view("A", "B", "总部") is True
    assert t.can_view("A", "B", "收银员") is False


def test_m6c_gate():
    """M6C 全绿才上线调拨。"""
    g = t.m6c_gate(True, "0", True)
    assert g["ok"] is True
    g2 = t.m6c_gate(True, "5", True)  # 在途未清零
    assert g2["ok"] is False
