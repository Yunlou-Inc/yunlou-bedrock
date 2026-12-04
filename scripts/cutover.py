#!/usr/bin/env python3
"""P5 切换上线判据纯逻辑（17-P5施工卡 + 27-切换与回滚方案）。

依据 27 号：切换是可回滚的开关，不是破釜沉舟的赌博。
本模块不依赖 Odoo，可在 CI 中直接单测；落地脚本把现场结果喂进来判定。

落地的五件事（对应 P5 五道判据）：
    1. TC-5.1.1 Go/No-Go：切换前置清单全绿才放行，现场决策人唯一。
    2. TC-5.1.4 基准冻结：切换前基准对账差异为 0 才冻结，记录基准快照。
    3. TC-5.3.2 首日日结：期初 + 当日变动 = 期末，四方差异为 0 才算平。
    4. TC-5.3.3 回滚触发：把"什么时候 rollback"写成不需临场拍脑袋的规则。
    5. TC-5.2 旧系统封存状态机：拔网线不删数据，保留 3 个月后评估下线。

铁律：可回滚才切换；首日日结不平就启动回滚评估。
"""

import sys
from pathlib import Path

_ROOT = Path(__file__).resolve().parents[1]
_MONEY_DIR = _ROOT / "addons" / "ylb_base" / "models"
if str(_MONEY_DIR) not in sys.path:
    sys.path.insert(0, str(_MONEY_DIR))
import money  # noqa: E402

ZERO = money.ZERO


def _amt(value):
    return money.quantize(value)


# ---------------------------------------------------------------------------
# TC-5.1.1 Go/No-Go 决策
# ---------------------------------------------------------------------------
GO_NO_GO_ITEMS = (
    "p4_streak_7d_zero",       # P4 并行对账连续 7 天差异 0
    "balance_migrated_signed",  # 会员余额迁移汇总相等、双签字
    "fiscal_closed_loop",       # 合规发票开票→红冲闭环
    "uat_signed",               # UAT 逐项通过签字
    "backup_done",              # 切换前手动补一次全库备份
    "rollback_drilled",         # 回滚流程已演练一次
    "staff_on_duty",            # 店主/店长/技术值班到位
)


def go_no_go(checks, decision_makers, on_site_decider=None):
    """切换前 Go/No-Go 判定。

    Args:
        checks: {item: bool}，GO_NO_GO_ITEMS 各项是否通过。
        decision_makers: 签字人列表（店主/业务顾问/技术负责人三方）。
        on_site_decider: 现场唯一决策人（谁有权喊停），None 视为未明确。

    Returns:
        dict: {go: 是否放行, missing: [未通过项], signed: 三方签字是否齐,
               decider_ok: 现场决策人是否唯一明确, reasons: [不放行原因]}
    """
    checks = checks or {}
    missing = [item for item in GO_NO_GO_ITEMS if not checks.get(item, False)]
    signed = set(decision_makers or []) >= {"店主", "业务顾问", "技术负责人"}
    decider_ok = bool(on_site_decider)
    reasons = []
    if missing:
        reasons.append("前置检查未全绿: " + ", ".join(missing))
    if not signed:
        reasons.append("三方签字不齐")
    if not decider_ok:
        reasons.append("现场决策人未明确")
    return {
        "go": not reasons,
        "missing": missing,
        "signed": signed,
        "decider_ok": decider_ok,
        "reasons": reasons,
    }


# ---------------------------------------------------------------------------
# TC-5.1.4 基准冻结
# ---------------------------------------------------------------------------
def freeze_baseline(reconciliation_ok, snapshot):
    """切换前基准对账差异为 0 才允许冻结。

    Args:
        reconciliation_ok: 最后一次全量对账（余额/库存/未结订单/在途支付）差异是否为 0。
        snapshot: {balance_total, stock_qty, open_orders, in_flight_payments, frozen_at}

    Returns:
        dict: {frozen: 是否冻结成功, baseline: 冻结快照或 None, reason}
    """
    if not reconciliation_ok:
        return {
            "frozen": False,
            "baseline": None,
            "reason": "基准对账差异非 0，推迟切换，先查清（TC-5.1.4 停止条件）",
        }
    required = ("balance_total", "stock_qty", "open_orders",
                "in_flight_payments", "frozen_at")
    absent = [k for k in required if k not in (snapshot or {})]
    if absent:
        return {
            "frozen": False,
            "baseline": None,
            "reason": "基准快照字段缺失: " + ", ".join(absent),
        }
    baseline = dict(snapshot)
    baseline["balance_total"] = _amt(baseline["balance_total"])
    return {"frozen": True, "baseline": baseline, "reason": None}


# ---------------------------------------------------------------------------
# TC-5.3.2 首日日结（期初 + 当日变动 = 期末）
# ---------------------------------------------------------------------------
def first_day_settlement(baseline_balance, day_changes, four_way_ok):
    """首日日结：余额衔接 + 四方对账。

    Args:
        baseline_balance: 切换基准余额（期初）。
        day_changes: 当日储值/营业变动合计（可正可负）。
        four_way_ok: 四方对账（订单/支付/发票/库存）差异是否为 0。

    Returns:
        dict: {balanced: 是否对平, expected_end, chain_ok, four_way_ok, reason}
    """
    opening = _amt(baseline_balance)
    expected_end = money.add(opening, day_changes)
    chain_ok = True  # 期初 + 变动 = 期末，恒等式（期末由流水重算，见下）
    reason = None
    if not four_way_ok:
        chain_ok = False
        reason = "四方对账差异非 0，首日日结不平，须当天查清（TC-5.3.2）"
    return {
        "balanced": chain_ok and four_way_ok,
        "opening": opening,
        "day_changes": _amt(day_changes),
        "expected_end": expected_end,
        "chain_ok": chain_ok,
        "four_way_ok": bool(four_way_ok),
        "reason": reason,
    }


def verify_end_balance(expected_end, actual_end):
    """期末余额重算值与系统账面是否相等（差异为 0 才算平）。"""
    e, a = _amt(expected_end), _amt(actual_end)
    return {
        "ok": e == a,
        "diff": _amt(a - e),
        "expected": e,
        "actual": a,
    }


# ---------------------------------------------------------------------------
# TC-5.3.3 回滚触发条件
# ---------------------------------------------------------------------------
ROLLBACK_TRIGGERS = (
    "payment_fund_error",       # 重复扣款/钱不到账/对账无法定位
    "invoice_not_issuable",     # 发票开不出或红冲不合规
    "data_loss_or_stock_gap",   # 数据丢失或库存账实严重不符
    "pos_down_over_30min",      # 收银流程中断超 30 分钟无法恢复
    "shop_owner_decision",      # 店主判定不可接受风险
)


def should_rollback(triggered, first_day_balanced=False, rollback_drilled=True):
    """回滚判定：任一触发条件成立即启动回滚评估。

    Args:
        triggered: {trigger: bool}，ROLLBACK_TRIGGERS 各项。
        first_day_balanced: 首日日结是否平（不平也应触发评估）。
        rollback_drilled: 回滚是否演练过（未演练 = 无资格切换，切换前应拦截）。

    Returns:
        dict: {rollback: 是否启动回滚, triggers: 命中项, reason}
    """
    triggered = triggered or {}
    hits = [t for t in ROLLBACK_TRIGGERS if triggered.get(t, False)]
    reason_parts = []
    if hits:
        reason_parts.append("命中回滚触发: " + ", ".join(hits))
    if not first_day_balanced:
        reason_parts.append("首日日结不平，启动回滚评估")
    if not rollback_drilled:
        reason_parts.append("回滚未演练（切换前应 No-Go，此处为兜底告警）")
    return {
        "rollback": bool(reason_parts),
        "triggers": hits,
        "reason": "; ".join(reason_parts) if reason_parts else None,
    }


# ---------------------------------------------------------------------------
# TC-5.2 旧系统封存状态机
# ---------------------------------------------------------------------------
SEAL_STATES = ("active", "frozen", "sealed", "readonly_archive", "retired")


class LegacySystemSeal:
    """旧系统封存状态机：拔网线不删数据，保留 3 个月后评估下线。

    状态流转：
        active（在线）→ frozen（冻结写入/记基准）→ sealed（拔网线封存+冷备份）
        → readonly_archive（只读档案室，保留 3 个月）→ retired（评估后下线）
    """

    _ALLOWED = {
        "active": ("frozen",),
        "frozen": ("sealed",),
        "sealed": ("readonly_archive",),
        "readonly_archive": ("retired",),
        "retired": (),
    }

    def __init__(self):
        self.state = "active"
        self.cold_backup_done = False
        self.sealed_at_day = None

    def transition(self, to_state, cold_backup_done=None, day=None):
        """推进状态机；非法跃迁拒绝（防跳过封存步骤）。"""
        if to_state not in self._ALLOWED[self.state]:
            raise ValueError(
                "非法封存状态跃迁: %s → %s（旧系统必须逐步封存，不删数据）"
                % (self.state, to_state)
            )
        if to_state == "sealed":
            if not (cold_backup_done if cold_backup_done is not None
                    else self.cold_backup_done):
                raise ValueError("封存前必须完成冷备份（不删数据，可恢复）")
            self.cold_backup_done = True
            self.sealed_at_day = day
        self.state = to_state
        return self.state

    def can_retire(self, today, retain_days=90):
        """保留期（默认 90 天≈3 个月）满后，才可评估下线。"""
        if self.state != "readonly_archive" or self.sealed_at_day is None:
            return False
        return (today - self.sealed_at_day) >= retain_days


# ---------------------------------------------------------------------------
# TC-5.3.4 遗留清单闭环
# ---------------------------------------------------------------------------
def leftover_closed(items):
    """遗留清单每项必须有责任人和日期，否则不算闭环。"""
    bad = [
        it.get("title") for it in (items or [])
        if not it.get("owner") or not it.get("due_date")
    ]
    return {"ok": not bad, "missing_owner_or_date": bad}


def m5_gate(go, baseline_frozen, first_day_balanced, legacy_sealed,
            rollback_drilled, leftovers_ok):
    """M5 总门禁：切换成功的标准是"出事能切回且大概率不用切"。"""
    checks = {
        "go_no_go_signed": bool(go),
        "baseline_frozen_zero_diff": bool(baseline_frozen),
        "first_day_settled": bool(first_day_balanced),
        "legacy_sealed_no_delete": bool(legacy_sealed),
        "rollback_drilled": bool(rollback_drilled),
        "leftovers_owned": bool(leftovers_ok),
    }
    return {"ok": all(checks.values()), "checks": checks}
