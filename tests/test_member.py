"""会员储值账本纯逻辑单测（CI 必跑）。

验证一票否决项的四条铁律（21/23 号方案）：
    余额变动必写流水 / 幂等不重复扣 / 不透支 / 退款原路回冲不重复。
"""

import importlib.util
import sys
from decimal import Decimal
from pathlib import Path

_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(_ROOT / "scripts"))


def _load(name, path):
    """按文件路径独立加载模块，避免多个测试文件同名 ledger.py 在 pytest 进程内冲突。"""
    spec = importlib.util.spec_from_file_location(name, path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


ledger = _load("member_ledger", _ROOT / "addons" / "ylb_member" / "models" / "ledger.py")
import migrate_balance  # noqa: E402


def test_deduct_writes_txn_and_updates_balance():
    bal, txns, reused = ledger.deduct("100", [], "10", "key-1", "pos", "O001")
    assert bal == Decimal("90.00")
    assert reused is False
    assert len(txns) == 1
    assert txns[0]["type"] == "consume"
    assert txns[0]["balance_after"] == Decimal("90.00")


def test_deduct_idempotent():
    bal, txns, _ = ledger.deduct("100", [], "10", "key-1")
    bal2, txns2, reused = ledger.deduct(bal, txns, "10", "key-1")
    assert reused is True
    assert bal2 == bal == Decimal("90.00")
    assert len(txns2) == 1  # 未新增流水


def test_deduct_no_overdraft():
    try:
        ledger.deduct("5", [], "10", "key-1")
        assert False, "应拦截透支"
    except ValueError as e:
        assert "余额不足" in str(e)


def test_recharge_then_consume():
    bal, txns, _ = ledger.recharge("0", [], "200", "r-1")
    assert bal == Decimal("200.00")
    bal, txns, _ = ledger.deduct(bal, txns, "50", "c-1")
    assert bal == Decimal("150.00")
    assert len(txns) == 2


def test_refund_reverse_once():
    bal, txns, _ = ledger.deduct("100", [], "30", "consume-1")
    assert bal == Decimal("70.00")
    bal, txns, reused = ledger.refund_reverse(bal, txns, "consume-1")
    assert not reused
    assert bal == Decimal("100.00")
    # 再回冲一次必须被拦截（不重复回冲）
    bal2, txns2, reused2 = ledger.refund_reverse(bal, txns, "consume-1")
    assert reused2 is True
    assert bal2 == Decimal("100.00")


def test_balance_from_txns_matches():
    bal, txns, _ = ledger.recharge("0", [], "100", "r-1")
    bal, txns, _ = ledger.deduct(bal, txns, "40", "c-1")
    assert ledger.balance_from_txns(0, txns) == bal == Decimal("60.00")


def test_migration_verify_totals_exact():
    source = [
        {"phone": "13800000001", "amount": Decimal("10.50")},
        {"phone": "13800000002", "amount": Decimal("20.00")},
    ]
    target = [
        {"phone": "13800000001", "amount": Decimal("10.50")},
        {"phone": "13800000002", "amount": Decimal("20.00")},
    ]
    ok, report = migrate_balance.verify_totals(source, target)
    assert ok and report["amount_diff"] == Decimal("0.00")
    # 差一分钱都必须判不平
    target[1]["amount"] = Decimal("19.99")
    ok, report = migrate_balance.verify_totals(source, target)
    assert not ok and report["amount_diff"] == Decimal("-0.01")


def test_migration_clean_and_duplicate():
    rows = [
        {"手机号": "138 0000 0001", "余额": "10"},
        {"手机号": "+8613800000002", "余额": "20"},
        {"手机号": "13800000001", "余额": "5"},  # 重复
        {"手机号": "13800000003", "余额": "-1"},  # 负余额
        {"手机号": "13800000004", "余额": "abc"},  # 非数字
    ]
    valid, issues = migrate_balance.parse_balance_rows(rows)
    assert len(valid) == 2
    assert len(issues) == 3
