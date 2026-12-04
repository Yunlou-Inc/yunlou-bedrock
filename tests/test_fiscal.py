"""发票与红冲状态机纯逻辑单测（CI 必跑）。

验证合规红线（15-P3施工卡 WP-3.3）：
    开不出发票不放行 / 红冲规则服务商兜底 / 金额守恒 / 凭证串联差异定位。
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


fl = _load(
    "fiscal_ledger", _ROOT / "addons" / "ylb_fiscal" / "models" / "fiscal_ledger.py"
)


def _issued(amount="100.00"):
    inv = fl.new_invoice("O001", amount, "6.00")
    inv, d = fl.on_issue(inv, "success", "FP-001")
    assert d["ok"]
    return inv


def test_issue_success():
    """TC-3.3.2：开票成功放行。"""
    inv = fl.new_invoice("O001", "88.00")
    inv2, d = fl.on_issue(inv, "success", "FP-001")
    assert inv2["status"] == "issued"
    assert d["allow_pass"] is True
    assert d["invoice_no"] == "FP-001"


def test_issue_failed_no_pass():
    """TC-3.3.2：开不出发票不放行（合规红线，一票否决）。"""
    inv = fl.new_invoice("O002", "88.00")
    inv2, d = fl.on_issue(inv, "failed")
    assert inv2["status"] == "failed"
    assert d["allow_pass"] is False
    assert d["ok"] is False


def test_reverse_service_denied():
    """TC-3.3.3：服务商拒绝红冲（如跨月规则），本方不自行放行。"""
    inv = _issued()
    inv2, d = fl.on_reverse(
        inv, "100.00", {"allowed": False, "reason": "跨月红冲需按服务商规则"}
    )
    assert d["ok"] is False
    assert inv2["status"] == "issued"  # 状态不变
    assert "跨月" in d["error"]


def test_partial_then_full_reverse():
    """部分红冲 → 全额红冲，金额守恒。"""
    inv = _issued("100.00")
    inv1, d1 = fl.on_reverse(inv, "30.00", {"allowed": True}, "HZ-001")
    assert inv1["status"] == "partial_reversed"
    assert inv1["reversed_amount"] == Decimal("30.00")
    assert d1["net_amount"] == Decimal("70.00")
    inv2, d2 = fl.on_reverse(inv1, "70.00", {"allowed": True}, "HZ-002")
    assert inv2["status"] == "reversed"
    assert inv2["reversed_amount"] == Decimal("100.00")
    assert d2["net_amount"] == Decimal("0.00")
    assert len(inv2["reverse_records"]) == 2


def test_reverse_exceed_rejected():
    """累计红冲不得超过开票金额。"""
    inv = _issued("50.00")
    inv2, d = fl.on_reverse(inv, "60.00", {"allowed": True})
    assert d["ok"] is False
    assert "不得超过" in d["error"]


def test_voucher_chain_matched():
    """TC-3.3.4：发票净额 = 支付净额，凭证生成草稿。"""
    inv = _issued("100.00")
    voucher = fl.build_voucher(inv, "100.00", "O001")
    assert voucher["status"] == "draft"
    ok, detail = fl.verify_voucher_chain(voucher, inv, "100.00")
    assert ok and detail["voucher_diff"] == Decimal("0.00")


def test_voucher_chain_mismatch_detected():
    """凭证链差异能被定位（发票净额 ≠ 支付净额）。"""
    inv = _issued("100.00")
    inv, _ = fl.on_reverse(inv, "20.00", {"allowed": True}, "HZ-001")
    # 发票净额 80，支付净额仍是 100 → 差异挂起
    voucher = fl.build_voucher(inv, "100.00", "O001")
    assert voucher["status"] == "mismatch"
    assert voucher["diff"] == Decimal("-20.00")
    ok, _ = fl.verify_voucher_chain(voucher, inv, "100.00")
    assert ok is False


def test_voucher_after_full_reverse():
    """全额红冲后发票净额 0，支付也应净额 0（已全额退款）。"""
    inv = _issued("100.00")
    inv, _ = fl.on_reverse(inv, "100.00", {"allowed": True}, "HZ-001")
    voucher = fl.build_voucher(inv, "0.00", "O001")
    ok, _ = fl.verify_voucher_chain(voucher, inv, "0.00")
    assert ok
