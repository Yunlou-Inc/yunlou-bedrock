"""离线降级加固纯逻辑（P6 WP-6.4，依据 18-P6施工卡 + 业务取舍）。

重申店主已签字的业务规则：断网时低库存禁售，不承诺断网照常卖最后一件。

落地的四件事：
    1. TC-6.4.1 库存快照：带版本号与时间戳，过期快照明确标记，防篡改。
    2. TC-6.4.2 动态安全阈值：按周转率分档，后台可调，可乐与高端酒不同。
    3. TC-6.4.3 低库存禁售：离线可用量 <= 阈值置灰禁售，不产生事后追顾客冲突单。
    4. TC-6.4.4 联网账实校验：恢复联网后本地销售 vs 服务端重算，账实不符进人工队列。

停止点 4：快照过时导致超卖 → 改策略重测，不带着超卖风险上线。
"""

import sys
from pathlib import Path

_MONEY_DIR = Path(__file__).resolve().parents[2] / "ylb_base" / "models"
if str(_MONEY_DIR) not in sys.path:
    sys.path.insert(0, str(_MONEY_DIR))
import money  # noqa: E402

ZERO = money.ZERO


def to_qty(value):
    return money.to_decimal(value)


# ---- TC-6.4.1 库存快照 ----
class InventorySnapshot:
    """本地库存快照：版本号 + 时间戳 + 防篡改签名（简化为内容摘要）。

    联网时按周期推送到 POS；断网时用最后一次可信快照 + 本地销售扣减。
    """

    def __init__(self, qty, version, synced_at, signature=None):
        self.qty = to_qty(qty)
        self.version = int(version)
        self.synced_at = synced_at  # 毫秒时间戳
        self.signature = signature or self._sign(self.qty, self.version, synced_at)

    @staticmethod
    def _sign(qty, version, synced_at):
        """内容摘要（真实部署用 HMAC，此处纯逻辑可复现即可）。"""
        return "%s|%s|%s" % (qty, version, synced_at)

    def valid(self):
        """防篡改校验：签名与内容不符 → 快照不可信。"""
        return self.signature == self._sign(self.qty, self.version, self.synced_at)

    def is_stale(self, now_ms, ttl_ms):
        """过期判定：now - synced_at > ttl → 过期，必须明确标记。"""
        return (now_ms - self.synced_at) > ttl_ms


# ---- TC-6.4.2 动态安全阈值 ----
def safety_threshold(turnover_per_day, base=2, high=5, mid=1):
    """按周转率分档设阈值（不是拍脑袋的静态"3 件"）。

    高周转（如可乐）阈值高，低周转（如高端酒）阈值低。
    base 为默认，可按商品类目覆盖。
    """
    t = money.to_decimal(turnover_per_day)
    if t < ZERO:
        raise ValueError("周转率不能为负")
    if t >= money.to_decimal("10"):
        return high
    if t >= money.to_decimal("3"):
        return base
    return mid


class ThresholdConfig:
    """后台可配置的阈值：默认值 + 按商品覆盖 + 变更留痕。"""

    def __init__(self, default_turnover="3"):
        self.default = safety_threshold(default_turnover)
        self.overrides = {}  # product_id -> (阈值, 依据)
        self.change_log = []

    def set(self, product_id, threshold, reason, turnover=None):
        threshold = int(threshold)
        if threshold < 0:
            raise ValueError("阈值不能为负")
        self.overrides[product_id] = (threshold, reason)
        self.change_log.append({
            "product_id": product_id, "threshold": threshold, "reason": reason,
        })

    def get(self, product_id, turnover=None):
        if product_id in self.overrides:
            return self.overrides[product_id][0]
        if turnover is None:
            return self.default
        return safety_threshold(turnover)


# ---- TC-6.4.3 低库存禁售 ----
def block_low_stock(snapshot_qty, local_sold, threshold, stale=False, snapshot_valid=True):
    """离线售卖判定：可用量 = 快照 - 本地已售；<= 阈值或快照过期/无效 → 禁售。

    Returns:
        dict: {allowed, available, reason}
    """
    if not snapshot_valid:
        return {"allowed": False, "available": ZERO, "reason": "快照签名无效，禁止售卖"}
    if stale:
        return {"allowed": False, "available": ZERO, "reason": "快照过期，禁止售卖（防超卖）"}
    available = money.quantize(to_qty(snapshot_qty) - to_qty(local_sold))
    if available <= to_qty(threshold):
        return {"allowed": False, "available": available, "reason": "低于安全阈值，置灰禁售"}
    return {"allowed": True, "available": available, "reason": None}


# ---- TC-6.4.4 联网账实校验 ----
def verify_offline_settlement(local_sales, server_recompute, tolerance=0):
    """恢复联网后：本地销售累计 vs 服务端权威重算，差异进人工队列。

    local_sales: 离线期间本地记录的销售数量合计。
    server_recompute: 服务端按权威流水重算的应扣数量。
    """
    local = to_qty(local_sales)
    server = to_qty(server_recompute)
    diff = money.quantize(local - server)
    gap = abs(diff) > to_qty(tolerance)
    return {
        "ok": not gap,
        "diff": diff,
        "manual_queue": gap,  # 账实不符 → 进人工队列，不自动抹平
        "reason": None if not gap else "离线账实不符，差异 %s 进人工队列" % diff,
    }


def m6d_gate(low_stock_blocked_100pct, account_match, no_chase_conflicts):
    """M6D 门禁：低库存 100% 禁售、联网账实相符、无追顾客冲突单。"""
    checks = {
        "low_stock_blocked": bool(low_stock_blocked_100pct),
        "account_match": bool(account_match),
        "no_chase_conflicts": bool(no_chase_conflicts),
    }
    return {"ok": all(checks.values()), "checks": checks}
