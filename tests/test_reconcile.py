"""P4 并行验证对账纯逻辑单测（CI 必跑）。

验证 16-P4施工卡三道硬停止点与 M4 门禁：
    1. 会员余额双轨不一致 → 停。
    2. 连续 7 天差异非 0 → 延长并行期，计数器归零重计。
    3. 四方对账差异 → 定位到具体环节；差异队列逐条销项。

对账为王：本测试集确保"对不平不上线"是可执行的判据，不是口号。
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


r = _load("reconcile_daily", _ROOT / "scripts" / "reconcile_daily.py")


# ---- TC-4.1.3 会员余额双轨 ----
def test_balance_all_match():
    """20 名会员余额全一致 → 放行。"""
    balances = {f"M{i}": "100.00" for i in range(20)}
    res = r.reconcile_member_balances(balances, dict(balances))
    assert res["ok"] is True and res["checked"] == 20 and not res["mismatches"]


def test_balance_one_mismatch_blocks():
    """一名会员不一致 → 硬停止（钱的事不马虎）。"""
    new = {"M1": "100.00", "M2": "50.00"}
    old = {"M1": "100.00", "M2": "49.90"}
    res = r.reconcile_member_balances(new, old)
    assert res["ok"] is False
    assert res["mismatches"][0]["member_id"] == "M2"
    assert res["mismatches"][0]["diff"] == Decimal("0.10")


def test_balance_missing_member_is_diff():
    """一边有一边无 → 计为差异，不静默跳过。"""
    res = r.reconcile_member_balances({"M1": "10.00"}, {})
    assert res["ok"] is False and res["mismatches"][0]["member_id"] == "M1"


# ---- TC-4.2.1 订单逐笔对账 ----
def test_orders_all_match():
    """三键对齐全一致。"""
    orders = [
        {"order_no": "O1", "timestamp_ms": 1000, "amount": "10.00"},
        {"order_no": "O2", "timestamp_ms": 2000, "amount": "20.00"},
    ]
    res = r.reconcile_orders(orders, [dict(o) for o in orders])
    assert res["ok"] is True and res["diff_total"] == Decimal("0.00")


def test_orders_classify_three_diff_types():
    """三类差异分类到具体单。"""
    new = [
        {"order_no": "O1", "timestamp_ms": 1000, "amount": "10.00"},
        {"order_no": "O2", "timestamp_ms": 2000, "amount": "20.00"},
        {"order_no": "ONLY_NEW", "timestamp_ms": 3000, "amount": "5.00"},
    ]
    old = [
        {"order_no": "O1", "timestamp_ms": 1000, "amount": "10.00"},
        {"order_no": "O2", "timestamp_ms": 2000, "amount": "19.90"},
        {"order_no": "ONLY_OLD", "timestamp_ms": 4000, "amount": "8.00"},
    ]
    res = r.reconcile_orders(new, old)
    assert res["ok"] is False
    assert res["new_only"] == ["ONLY_NEW"]
    assert res["old_only"] == ["ONLY_OLD"]
    assert res["amount_mismatch"][0]["order_no"] == "O2"
    assert res["amount_mismatch"][0]["diff"] == Decimal("0.10")


def test_orders_time_mismatch_not_hard_diff():
    """时间戳超容差标记但 decisive 由人工定性，不自动抹平金额。"""
    new = [{"order_no": "O1", "timestamp_ms": 1000, "amount": "10.00"}]
    old = [{"order_no": "O1", "timestamp_ms": 5000, "amount": "10.00"}]
    res = r.reconcile_orders(new, old, ts_tolerance_ms=2000)
    assert res["ok"] is True  # 金额一致，时间差仅提示
    assert res["time_mismatch"][0]["delta_ms"] == 4000


# ---- TC-4.2.2 四方对账 ----
def test_four_way_all_equal():
    """四方逐单相等 → 对平。"""
    rec = {"order_no": "O1", "order": "50.00", "payment": "50.00",
           "invoice": "50.00", "stock": "50.00"}
    res = r.reconcile_four_way([rec])
    assert res["ok"] is True and res["checked"] == 1


def test_four_way_locate_broken_link():
    """任一方不符 → 定位到具体环节。"""
    rec = {"order_no": "O1", "order": "50.00", "payment": "50.00",
           "invoice": "49.00", "stock": "50.00"}
    res = r.reconcile_four_way([rec])
    assert res["ok"] is False
    assert res["mismatches"][0]["broken_links"] == ["invoice"]


def test_four_way_missing_invoice_is_break():
    """发票缺失（开不出）→ 记差异，不上线（P3 红线）。"""
    rec = {"order_no": "O1", "order": "50.00", "payment": "50.00",
           "invoice": None, "stock": "50.00"}
    res = r.reconcile_four_way([rec])
    assert res["ok"] is False
    assert "invoice" in res["mismatches"][0]["broken_links"]


# ---- TC-4.2.3 差异队列 ----
def test_queue_lifecycle():
    """差异逐条定性销项，不可跳过定性。"""
    q = r.DiscrepancyQueue()
    iid = q.add("amount_mismatch", "O2", "0.10", 1)
    assert not q.all_resolved()
    try:
        q.resolve(iid, "财务")  # 未定性不可销项
        assert False, "未定性不可直接销项"
    except ValueError:
        pass
    q.classify(iid, "real_error", "店长")
    q.resolve(iid, "财务")
    assert q.all_resolved()


def test_queue_rejects_unknown_type():
    """差异分类必须是三类之一。"""
    q = r.DiscrepancyQueue()
    iid = q.add("x", "O1", "1.00", 1)
    try:
        q.classify(iid, "随便写个类型", "店长")
        assert False, "未知分类应拒绝"
    except ValueError:
        pass


def test_queue_stale_detection():
    """跨日未销项差异被识别，次日优先处理。"""
    q = r.DiscrepancyQueue(max_age_days=1)
    q.add("four_way", "O1", "1.00", 1)  # 第 1 天发现
    assert len(q.stale_items(today=3)) == 1  # 距今 2 天 > 1 → 积压
    assert len(q.stale_items(today=2)) == 0


# ---- TC-4.2.4 连续 7 天清零 ----
def test_streak_requires_seven_days():
    """必须连续 7 天差异为 0 才放行。"""
    c = r.ConsecutiveZeroCounter()
    for d in range(1, 7):
        assert c.record(d, 0) is False  # 第 6 天仍未达标
    assert c.record(7, 0) is True  # 第 7 天达标


def test_streak_resets_on_nonzero():
    """任一天非 0 → 计数器归零重计，不许差不多。"""
    c = r.ConsecutiveZeroCounter()
    for d in range(1, 6):
        c.record(d, 0)
    assert c.count == 5
    assert c.record(6, 2) is False  # 有差异
    assert c.count == 0  # 归零
    for d in range(7, 14):
        c.record(d, 0)
    assert c.passed is True  # 重新连续 7 天


# ---- M4 门禁 ----
def test_m4_gate_all_green():
    """全绿才放行进入 P5。"""
    g = r.m4_gate(True, True, True, True, True, blocking_issues=0,
                  exception_scenarios_ok=True)
    assert g["ok"] is True


def test_m4_gate_any_red_blocks():
    """任一判据不过 → 停在 P4。"""
    g = r.m4_gate(True, True, True, True, False, blocking_issues=0)
    assert g["ok"] is False
    assert g["checks"]["streak_7_days_zero"] is False
    g2 = r.m4_gate(True, True, True, True, True, blocking_issues=1)
    assert g2["ok"] is False
