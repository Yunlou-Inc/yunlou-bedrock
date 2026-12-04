"""库存台账纯逻辑单测（CI 必跑）。

验证第二个硬停止点：库存对账差异为 0、防超卖、幂等、锁库存 TTL。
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


ledger = _load(
    "inventory_ledger", _ROOT / "addons" / "ylb_inventory" / "models" / "ledger.py"
)


def test_deduct_updates_and_writes_txn():
    new_qty, txns, reused = ledger.deduct("100", "0", [], "10", "k1", "O001")
    assert new_qty == Decimal("90.00")
    assert reused is False
    assert len(txns) == 1 and txns[0]["type"] == "deduct"


def test_deduct_idempotent():
    q, txns, _ = ledger.deduct("100", "0", [], "10", "k1")
    q2, txns2, reused = ledger.deduct(q, "0", txns, "10", "k1")
    assert reused is True and q2 == q == Decimal("90.00") and len(txns2) == 1


def test_no_oversell():
    try:
        ledger.deduct("5", "0", [], "10", "k1")
        assert False, "应拦截超卖"
    except ValueError as e:
        assert "不足" in str(e)


def test_available_accounts_for_locked():
    # 在库 100，锁定 30 → 可用 70；扣 80 应失败
    try:
        ledger.deduct("100", "30", [], "80", "k1")
        assert False, "锁定部分不可售"
    except ValueError:
        pass
    assert ledger.available("100", "30") == Decimal("70.00")


def test_receive_and_adjust():
    new_qty, txn = ledger.receive("90", "10", "IN001")
    assert new_qty == Decimal("100.00") and txn["type"] == "receive"
    new_qty, txn = ledger.adjust("100", "95", "PD001")
    assert new_qty == Decimal("95.00") and txn["qty"] == Decimal("-5.00")
    new_qty, txn = ledger.adjust("95", "95", "PD002")
    assert txn is None  # 无差异不写流水


def test_reserve_and_release():
    locked, txn = ledger.reserve("100", "0", "30", "r1", "2026-01-01 00:00:00")
    assert locked == Decimal("30.00")
    assert ledger.available("100", locked) == Decimal("70.00")
    locked2, txn2 = ledger.release(locked, "30")
    assert locked2 == Decimal("0.00") and txn2["type"] == "release"


def test_reconcile_exact():
    # 入100 卖10 → 流水累计 90，账面 90，差异 0
    rows = [
        {"qty": Decimal("100"), "type": "receive"},
        {"qty": Decimal("-10"), "type": "deduct"},
    ]
    expected = ledger.reconcile(0, rows)
    ok, diff = ledger.verify_reconcile("90", expected)
    assert ok and diff == Decimal("0.00")
    # 账面 89 → 差异 -1，判不平
    ok, diff = ledger.verify_reconcile("89", expected)
    assert not ok and diff == Decimal("-1.00")
