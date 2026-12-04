"""P5 切换上线判据纯逻辑单测（CI 必跑）。

验证 17-P5施工卡三条硬停止点与 M5 门禁：
    1. 基准对账非 0 / M4 未全绿 → 推迟切换。
    2. 首笔交易走不通 → 当场回退（此处由回滚触发判据覆盖）。
    3. 首日日结不平或触发回滚条件 → 启动回滚，先恢复营业。

切换的本质：可回滚才切换，出事能切回且大概率不用切。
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


c = _load("cutover", _ROOT / "scripts" / "cutover.py")


def _all_checks(**overrides):
    base = {item: True for item in c.GO_NO_GO_ITEMS}
    base.update(overrides)
    return base


# ---- TC-5.1.1 Go/No-Go ----
def test_go_when_all_green():
    """全绿 + 三方签字 + 决策人明确 → Go。"""
    r = c.go_no_go(_all_checks(), ["店主", "业务顾问", "技术负责人"], "店长")
    assert r["go"] is True


def test_no_go_on_any_red():
    """任一项不过 → No-Go，延期切换。"""
    r = c.go_no_go(_all_checks(backup_done=False),
                   ["店主", "业务顾问", "技术负责人"], "店长")
    assert r["go"] is False
    assert "backup_done" in r["missing"]


def test_no_go_missing_sign_or_decider():
    """签字不齐或决策人未明确 → No-Go。"""
    r = c.go_no_go(_all_checks(), ["店主", "技术负责人"], None)
    assert r["go"] is False
    assert r["signed"] is False and r["decider_ok"] is False


# ---- TC-5.1.4 基准冻结 ----
def test_freeze_when_reconciliation_ok():
    """基准对账差异为 0 → 冻结成功。"""
    snap = {"balance_total": "1000.00", "stock_qty": 500, "open_orders": 0,
            "in_flight_payments": 0, "frozen_at": "2026-01-05 07:30"}
    r = c.freeze_baseline(True, snap)
    assert r["frozen"] is True
    assert r["baseline"]["balance_total"] == Decimal("1000.00")


def test_freeze_blocked_on_diff():
    """基准对账差异非 0 → 推迟切换，不冻结。"""
    snap = {"balance_total": "1000.00", "stock_qty": 500, "open_orders": 0,
            "in_flight_payments": 0, "frozen_at": "x"}
    r = c.freeze_baseline(False, snap)
    assert r["frozen"] is False and r["baseline"] is None


def test_freeze_blocked_on_missing_field():
    """基准快照字段缺失 → 不冻结（口径不完整）。"""
    r = c.freeze_baseline(True, {"balance_total": "1.00"})
    assert r["frozen"] is False


# ---- TC-5.3.2 首日日结 ----
def test_first_day_balanced():
    """期初 + 变动 = 期末，四方对平 → 首日日结平。"""
    r = c.first_day_settlement("1000.00", "200.50", four_way_ok=True)
    assert r["balanced"] is True
    assert r["expected_end"] == Decimal("1200.50")
    v = c.verify_end_balance(r["expected_end"], "1200.50")
    assert v["ok"] is True and v["diff"] == Decimal("0.00")


def test_first_day_not_balanced_blocks():
    """四方差异非 0 → 首日日结不平，启动回滚评估。"""
    r = c.first_day_settlement("1000.00", "200.00", four_way_ok=False)
    assert r["balanced"] is False
    assert "四方" in r["reason"]


def test_end_balance_mismatch():
    """期末重算与账面不符 → 差异非零。"""
    v = c.verify_end_balance("1200.00", "1199.90")
    assert v["ok"] is False and v["diff"] == Decimal("-0.10")


# ---- TC-5.3.3 回滚触发 ----
def test_no_rollback_when_clean():
    """无触发、首日平 → 不回滚。"""
    r = c.should_rollback({t: False for t in c.ROLLBACK_TRIGGERS},
                          first_day_balanced=True)
    assert r["rollback"] is False


def test_rollback_on_payment_error():
    """支付资金异常 → 立即回滚。"""
    t = {k: False for k in c.ROLLBACK_TRIGGERS}
    t["payment_fund_error"] = True
    r = c.should_rollback(t, first_day_balanced=True)
    assert r["rollback"] is True
    assert "payment_fund_error" in r["triggers"]


def test_rollback_on_unbalanced_first_day():
    """首日不平即使无显式触发 → 启动回滚评估。"""
    t = {k: False for k in c.ROLLBACK_TRIGGERS}
    r = c.should_rollback(t, first_day_balanced=False)
    assert r["rollback"] is True


# ---- TC-5.2 旧系统封存 ----
def test_seal_lifecycle_and_retention():
    """封存状态机逐步推进，保留期未满不可下线。"""
    s = c.LegacySystemSeal()
    assert s.transition("frozen") == "frozen"
    assert s.transition("sealed", cold_backup_done=True, day=100) == "sealed"
    assert s.transition("readonly_archive") == "readonly_archive"
    assert s.can_retire(today=150, retain_days=90) is False
    assert s.can_retire(today=190, retain_days=90) is True


def test_seal_requires_backup_and_no_skip():
    """封存前必须冷备份；不可跳过中间状态。"""
    s = c.LegacySystemSeal()
    try:
        s.transition("sealed", cold_backup_done=False)  # 跳过 frozen
        assert False, "非法跃迁应拒绝"
    except ValueError:
        pass
    s.transition("frozen")
    try:
        s.transition("sealed", cold_backup_done=False)
        assert False, "无冷备份不可封存"
    except ValueError:
        pass


# ---- TC-5.3.4 遗留清单 ----
def test_leftover_closure():
    """遗留项必须有责任人与日期。"""
    r = c.leftover_closed([{"title": "优化小票", "owner": "前端", "due_date": "2026-02-01"}])
    assert r["ok"] is True
    r2 = c.leftover_closed([{"title": "优化小票", "owner": "", "due_date": "2026-02-01"}])
    assert r2["ok"] is False


# ---- M5 门禁 ----
def test_m5_gate():
    """M5 全绿才进入 P6。"""
    g = c.m5_gate(True, True, True, True, True, True)
    assert g["ok"] is True
    g2 = c.m5_gate(True, True, False, True, True, True)  # 首日不平
    assert g2["ok"] is False
