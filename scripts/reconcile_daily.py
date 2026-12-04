#!/usr/bin/env python3
"""P4 并行验证逐日对账纯逻辑（16-P4施工卡 WP-4.1/4.2）。

依据 22-对账与资金核验方案：对账为王，差异进人工队列、不自动抹平。
本模块不依赖 Odoo，可在 CI 中直接单测；Odoo 侧脚本负责拉取两边数据喂进来。

落地的四件事（对应四道判据）：
    1. TC-4.1.3 会员余额双轨一致性：20 名活跃会员余额逐人比对，差异为 0 才放行。
    2. TC-4.2.1 订单级逐笔对账：按订单号对齐，三类差异分类到具体单。
    3. TC-4.2.2 四方对账：订单 / 支付 / 发票 / 库存 四金额逐单相等。
    4. TC-4.2.3 差异队列：每条差异当天定性、销项跟踪，不消失不掩盖。
    5. TC-4.2.4 连续 7 天差异清零计数器：任一天非 0 即归零重计。

金额全程 Decimal，经 money 量化到分。差异一律显式记录，绝不静默抹平。
"""

import sys
from pathlib import Path

_ROOT = Path(__file__).resolve().parents[1]
_MONEY_DIR = _ROOT / "addons" / "ylb_base" / "models"
if str(_MONEY_DIR) not in sys.path:
    sys.path.insert(0, str(_MONEY_DIR))
import money  # noqa: E402

ZERO = money.ZERO
REQUIRED_ZERO_DAYS = 7  # M4 硬门禁：连续 7 天差异为 0


def _amt(value):
    """金额统一量化到分。"""
    return money.quantize(value)


# ---------------------------------------------------------------------------
# TC-4.1.3 会员余额双轨一致性（钱的基准，停止点 1）
# ---------------------------------------------------------------------------
def reconcile_member_balances(new_balances, old_balances):
    """同一会员两边余额逐人比对。

    Args:
        new_balances: {member_id: balance}，新系统余额。
        old_balances: {member_id: balance}，旧系统账务基准余额。

    Returns:
        dict: {
            ok: 是否完全一致（差异为 0），
            mismatches: [{member_id, new, old, diff}...],
            checked: 比对人数,
        }
    """
    new_balances = new_balances or {}
    old_balances = old_balances or {}
    mismatches = []
    for member_id in sorted(set(new_balances) | set(old_balances)):
        if member_id not in new_balances or member_id not in old_balances:
            # 一边有、一边无：按 0 对齐后即为差异
            new = _amt(new_balances.get(member_id, ZERO))
            old = _amt(old_balances.get(member_id, ZERO))
        else:
            new = _amt(new_balances[member_id])
            old = _amt(old_balances[member_id])
        if new != old:
            mismatches.append({
                "member_id": member_id,
                "new": new,
                "old": old,
                "diff": _amt(new - old),
            })
    return {
        "ok": not mismatches,
        "mismatches": mismatches,
        "checked": len(set(new_balances) | set(old_balances)),
    }


# ---------------------------------------------------------------------------
# TC-4.2.1 订单级逐笔对账
# ---------------------------------------------------------------------------
def reconcile_orders(new_orders, old_orders, ts_tolerance_ms=2000):
    """按订单号对齐新旧系统交易，三类差异分类到具体单。

    Args:
        new_orders: [{order_no, timestamp_ms, amount}, ...] 新系统（真收银）。
        old_orders: [{order_no, timestamp_ms, amount}, ...] 旧系统（同步补录基准）。
        ts_tolerance_ms: 时间戳容差，超出记为 time_mismatch（双录时差嫌疑，供人工定性）。

    Returns:
        dict: {
            ok: 三类硬差异是否均为 0,
            new_only: [order_no...] 仅新系统有（旧系统漏录）,
            old_only: [order_no...] 仅旧系统有（新系统漏单）,
            amount_mismatch: [{order_no, new, old, diff}...] 两边金额不同,
            time_mismatch: [{order_no, new_ts, old_ts, delta_ms}...] 时间戳超容差（非硬差异）,
            new_total, old_total, diff_total,
            new_count, old_count,
        }
    """
    new_idx = {o["order_no"]: o for o in (new_orders or [])}
    old_idx = {o["order_no"]: o for o in (old_orders or [])}

    new_only = sorted(set(new_idx) - set(old_idx))
    old_only = sorted(set(old_idx) - set(new_idx))

    amount_mismatch = []
    time_mismatch = []
    for order_no in sorted(set(new_idx) & set(old_idx)):
        new, old = new_idx[order_no], old_idx[order_no]
        na, oa = _amt(new["amount"]), _amt(old["amount"])
        if na != oa:
            amount_mismatch.append({
                "order_no": order_no,
                "new": na,
                "old": oa,
                "diff": _amt(na - oa),
            })
        nt, ot = new.get("timestamp_ms"), old.get("timestamp_ms")
        if nt is not None and ot is not None and abs(nt - ot) > ts_tolerance_ms:
            time_mismatch.append({
                "order_no": order_no,
                "new_ts": nt,
                "old_ts": ot,
                "delta_ms": abs(nt - ot),
            })

    new_total = money.add(*[_amt(o["amount"]) for o in (new_orders or [])])
    old_total = money.add(*[_amt(o["amount"]) for o in (old_orders or [])])
    ok = not new_only and not old_only and not amount_mismatch
    return {
        "ok": ok,
        "new_only": new_only,
        "old_only": old_only,
        "amount_mismatch": amount_mismatch,
        "time_mismatch": time_mismatch,
        "new_total": new_total,
        "old_total": old_total,
        "diff_total": _amt(new_total - old_total),
        "new_count": len(new_orders or []),
        "old_count": len(old_orders or []),
    }


# ---------------------------------------------------------------------------
# TC-4.2.2 四方对账（订单-支付-发票-库存）
# ---------------------------------------------------------------------------
FOUR_LINKS = ("order", "payment", "invoice", "stock")


def reconcile_four_way(records):
    """四方逐单校验：订单应付 = 支付到账 = 发票金额 = 库存扣减金额。

    Args:
        records: [{
            order_no,
            order:   订单应付金额,
            payment: 支付到账净额（amount - refunded_amount，仅 success）,
            invoice: 发票金额（None 视为"发票缺失"，按 P3 红线记差异）,
            stock:   库存扣减对应销售金额,
        }, ...]

    Returns:
        dict: {
            ok: 全部四方相等,
            mismatches: [{order_no, values, broken_links}...],
            checked: 校验单数,
        }
    """
    mismatches = []
    for rec in (records or []):
        values = {}
        for link in FOUR_LINKS:
            raw = rec.get(link)
            values[link] = None if raw is None else _amt(raw)
        present = [values[link] for link in FOUR_LINKS if values[link] is not None]
        missing = [link for link in FOUR_LINKS if values[link] is None]
        broken = list(missing)
        if present:
            baseline = present[0]
            broken.extend(
                link for link in FOUR_LINKS
                if values[link] is not None and values[link] != baseline
            )
        if broken:
            mismatches.append({
                "order_no": rec.get("order_no"),
                "values": values,
                "broken_links": broken,
            })
    return {
        "ok": not mismatches,
        "mismatches": mismatches,
        "checked": len(records or []),
    }


# ---------------------------------------------------------------------------
# TC-4.2.3 差异分类与人工队列
# ---------------------------------------------------------------------------
DISCREPANCY_TYPES = ("real_error", "dual_entry_timing", "known_exempt")
ITEM_STATUS = ("pending", "classified", "resolved")


class DiscrepancyQueue:
    """差异队列：差异不消失、不掩盖，逐条定性销项。

    状态流转：pending → classified（当天定性）→ resolved（修复/冲正后销项）。
    跨日未销项（pending/classified 超过 max_age_days）需次日优先处理。
    """

    def __init__(self, max_age_days=1):
        self.max_age_days = max_age_days
        self._items = []
        self._seq = 0

    def add(self, kind, order_no, amount, found_day):
        """登记一条差异。

        Args:
            kind: 差异类别（如 order_new_only / amount_mismatch / four_way / balance）。
            order_no: 关联订单号（余额差异可传 member_id）。
            amount: 差异金额。
            found_day: 发现日（整数日序号或业务日期字符串，用于计算跨日）。
        Returns:
            int: 差异条目 id。
        """
        self._seq += 1
        self._items.append({
            "id": self._seq,
            "kind": kind,
            "order_no": order_no,
            "amount": _amt(amount),
            "found_day": found_day,
            "dtype": None,
            "handler": None,
            "status": "pending",
        })
        return self._seq

    def classify(self, item_id, dtype, handler):
        """当天定性：真实错误 / 双录时差 / 已知豁免。"""
        if dtype not in DISCREPANCY_TYPES:
            raise ValueError("未知差异分类: %s" % dtype)
        item = self._get(item_id)
        if item["status"] != "pending":
            raise ValueError("已定性差异不可重复定性")
        item["dtype"] = dtype
        item["handler"] = handler
        item["status"] = "classified"
        return item

    def resolve(self, item_id, handler):
        """修复或冲正后销项；只有已定性条目可销项。"""
        item = self._get(item_id)
        if item["status"] != "classified":
            raise ValueError("未定性差异不可直接销项（须先定性）")
        item["handler"] = handler
        item["status"] = "resolved"
        return item

    def _get(self, item_id):
        for item in self._items:
            if item["id"] == item_id:
                return item
        raise KeyError("差异条目不存在: %s" % item_id)

    def pending_items(self):
        """未销项（含未定性/已定性未修复）条目。"""
        return [i for i in self._items if i["status"] != "resolved"]

    def stale_items(self, today):
        """跨日未销项：发现日距今超过 max_age_days，须次日优先处理。"""
        return [
            i for i in self.pending_items()
            if _day_of(today) - _day_of(i["found_day"]) > self.max_age_days
        ]

    def all_resolved(self):
        """当日差异是否全部销项。"""
        return not self.pending_items()


def _day_of(value):
    """把日序号或 'YYYYMMDD' 字符串转成可比较的整数日序号。"""
    if isinstance(value, int):
        return value
    from datetime import datetime
    return datetime.strptime(str(value), "%Y%m%d").toordinal()


# ---------------------------------------------------------------------------
# TC-4.2.4 连续 7 天差异清零计数器（M4 硬门禁）
# ---------------------------------------------------------------------------
class ConsecutiveZeroCounter:
    """连续 N 天差异为 0 计数器：任一天非 0，计数器归零重计。

    这是"用时间换确定性"的落地——7 天不是拍脑袋，是让足够多的真实交易
    （含周末高峰、含各种异常）跑一遍。不许"差不多就算了"。
    """

    def __init__(self, required_days=REQUIRED_ZERO_DAYS):
        self.required_days = required_days
        self.count = 0
        self.history = []

    def record(self, day, diff_count):
        """登记一天的差异笔数，返回是否达成门禁。

        Args:
            day: 业务日期（整数日序号或 'YYYYMMDD'）。
            diff_count: 当日差异笔数（0 表示对平）。
        Returns:
            bool: 是否已连续 required_days 天差异为 0。
        """
        diff_count = int(diff_count)
        if diff_count < 0:
            raise ValueError("差异笔数不能为负")
        if diff_count == 0:
            self.count += 1
        else:
            self.count = 0  # 归零重计，不许跳过
        self.history.append({"day": day, "diff_count": diff_count, "streak": self.count})
        return self.passed

    @property
    def passed(self):
        return self.count >= self.required_days

    def reset(self):
        """外部判定需重新计时时显式清零（如配置变更、系统改动后）。"""
        self.count = 0


# ---------------------------------------------------------------------------
# M4 门禁汇总
# ---------------------------------------------------------------------------
def m4_gate(balance_ok, order_ok, four_way_ok, queue_all_resolved, streak_passed,
            blocking_issues=0, exception_scenarios_ok=True):
    """M4 总门禁：所有判据齐了才放行进入 P5。

    对应 16-P4施工卡 M4 表 + 三道硬停止点。
    blocking_issues: 收银员试用阻断级问题数（须为 0）。
    exception_scenarios_ok: 7 项异常场景是否全部通过。
    """
    checks = {
        "balance_zero_diff": bool(balance_ok),
        "order_zero_diff": bool(order_ok),
        "four_way_zero_diff": bool(four_way_ok),
        "discrepancies_resolved": bool(queue_all_resolved),
        "streak_7_days_zero": bool(streak_passed),
        "blocking_issues_zero": int(blocking_issues) == 0,
        "exception_scenarios_pass": bool(exception_scenarios_ok),
    }
    return {
        "ok": all(checks.values()),
        "checks": checks,
    }
