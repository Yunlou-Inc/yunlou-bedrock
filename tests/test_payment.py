"""支付状态机与对账纯逻辑单测（CI 必跑）。

验证合规红线（15-P3施工卡 WP-3.2）：
    支付成功才落单 / 失败不落单 / 超时查单 / 幂等 / 退款闭环 / 对账差异定位。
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
    "payment_ledger", _ROOT / "addons" / "ylb_payment" / "models" / "payment_ledger.py"
)
reconcile = _load(
    "reconcile_payment",
    _ROOT / "addons" / "ylb_payment" / "scripts" / "reconcile_payment.py",
)


def test_success_allows_order():
    """TC-3.2.3：支付成功才落单。"""
    p = ledger.new_payment("O001", "50.00")
    p2, decision = ledger.on_callback(p, "GW-001", "success", "50.00")
    assert p2["status"] == "success"
    assert decision["order_allowed"] is True


def test_failed_no_order():
    """TC-3.2.3：支付失败不落单。"""
    p = ledger.new_payment("O002", "50.00")
    p2, decision = ledger.on_callback(p, "GW-002", "failed")
    assert p2["status"] == "failed"
    assert decision["order_allowed"] is False


def test_duplicate_callback_idempotent():
    """TC-3.2.3：重复回调不重复落单。"""
    p = ledger.new_payment("O003", "30.00")
    p1, d1 = ledger.on_callback(p, "GW-003", "success", "30.00")
    p2, d2 = ledger.on_callback(p1, "GW-003", "success", "30.00")
    assert d2["reused"] is True
    assert d2["order_allowed"] is True  # 返回原结果，但不重复建单
    assert p2["status"] == "success"


def test_amount_mismatch_rejected():
    """金额不符（短款）拒绝，防少付。"""
    p = ledger.new_payment("O004", "50.00")
    try:
        ledger.on_callback(p, "GW-004", "success", "49.99")
        assert False, "短款应被拦截"
    except ValueError as e:
        assert "金额不符" in str(e)


def test_illegal_transition_rejected():
    """失败单不能直接→成功（须重开新单），防状态乱跳。"""
    p = ledger.new_payment("O005", "10.00")
    p, _ = ledger.on_callback(p, "GW-005", "failed")
    # 不同流水号：走状态扭转表拦截
    try:
        ledger.on_callback(p, "GW-005-RETRY", "success")
        assert False, "非法扭转应拦截"
    except ValueError as e:
        assert "非法状态扭转" in str(e)
    # 同一流水号结果矛盾：走幂等分支拦截
    try:
        ledger.on_callback(p, "GW-005", "success")
        assert False, "矛盾回调应拦截"
    except ValueError as e:
        assert "矛盾" in str(e)


def test_timeout_manual_queue():
    """TC-3.2.4：超时挂人工，不自动落单。"""
    p = ledger.new_payment("O006", "20.00")
    p2, decision = ledger.on_timeout(p)
    assert p2["status"] == "unknown"
    assert decision["order_allowed"] is False
    assert decision["manual_queue"] is True


def test_query_recovers_result():
    """TC-3.2.4：查单找回真实结果后可落单。"""
    p = ledger.new_payment("O007", "20.00")
    p, _ = ledger.on_timeout(p)
    p2, decision = ledger.on_query_result(p, "success", "GW-007")
    assert p2["status"] == "success"
    assert decision["order_allowed"] is True
    assert p2["external_txn"] == "GW-007"


def test_refund_full_and_partial():
    """TC-3.2.6：全额退款转 refunded，部分退款保持 success。"""
    p = ledger.new_payment("O008", "100.00")
    p, _ = ledger.on_callback(p, "GW-008", "success", "100.00")
    p1, d1 = ledger.on_refund(p, "30.00", "RF-001")
    assert p1["status"] == "success"  # 部分退款
    assert p1["refunded_amount"] == Decimal("30.00")
    assert d1["need_fiscal_reverse"] is True
    p2, d2 = ledger.on_refund(p1, "70.00", "RF-002")
    assert p2["status"] == "refunded"  # 全额退完
    assert p2["refunded_amount"] == Decimal("100.00")


def test_refund_exceed_rejected():
    """累计退款不得超过实付。"""
    p = ledger.new_payment("O009", "50.00")
    p, _ = ledger.on_callback(p, "GW-009", "success", "50.00")
    try:
        ledger.on_refund(p, "60.00", "RF-003")
        assert False, "超额退款应拦截"
    except ValueError:
        pass


def test_reconcile_all_match():
    """TC-3.2.5：账实相符差异为 0。"""
    local = [
        {"external_txn": "GW-A", "amount": "10.00", "refunded_amount": "0", "status": "success"},
        {"external_txn": "GW-B", "amount": "20.00", "refunded_amount": "0", "status": "success"},
    ]
    gateway = [
        {"external_txn": "GW-A", "amount": "10.00", "status": "success"},
        {"external_txn": "GW-B", "amount": "20.00", "status": "success"},
    ]
    r = reconcile.reconcile(local, gateway)
    assert r["ok"] is True and r["diff_total"] == Decimal("0.00")


def test_reconcile_locates_differences():
    """差异能被定位到具体订单（掉单/漏单/金额不符）。"""
    local = [
        {"external_txn": "GW-A", "amount": "10.00", "refunded_amount": "0", "status": "success"},
        {"external_txn": "GW-B", "amount": "20.00", "refunded_amount": "0", "status": "success"},
    ]
    gateway = [
        {"external_txn": "GW-A", "amount": "10.00", "status": "success"},
        {"external_txn": "GW-C", "amount": "20.00", "status": "success"},  # 网关有本地无
    ]
    r = reconcile.reconcile(local, gateway)
    assert r["ok"] is False
    assert r["local_only"] == ["GW-B"]
    assert r["gateway_only"] == ["GW-C"]


def test_reconcile_amount_mismatch():
    """金额不符能定位并算出差异。"""
    local = [
        {"external_txn": "GW-A", "amount": "10.00", "refunded_amount": "0", "status": "success"},
    ]
    gateway = [{"external_txn": "GW-A", "amount": "9.90", "status": "success"}]
    r = reconcile.reconcile(local, gateway)
    assert r["ok"] is False
    assert r["amount_mismatch"][0]["diff"] == Decimal("-0.10")
