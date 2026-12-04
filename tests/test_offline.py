"""P6 WP-6.4 离线降级加固单测（CI 必跑）。

验证：快照版本/过期/防篡改、动态阈值分档、低库存禁售、联网账实校验。
依据 18-P6施工卡：快照过时导致超卖 → 改策略重测（停止点 4）。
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


o = _load("offline", _ROOT / "addons" / "ylb_offline" / "models" / "offline.py")


# ---- 快照 ----
def test_snapshot_valid_and_tamper():
    """快照签名校验；篡改后不可信。"""
    snap = o.InventorySnapshot(qty=10, version=3, synced_at=1000)
    assert snap.valid() is True
    snap.qty = Decimal("99")  # 篡改
    assert snap.valid() is False


def test_snapshot_stale_flag():
    """过期快照明确标记（防拿旧库存卖到最后一件）。"""
    snap = o.InventorySnapshot(qty=10, version=3, synced_at=1000)
    assert snap.is_stale(now_ms=3000, ttl_ms=1500) is True
    assert snap.is_stale(now_ms=2000, ttl_ms=1500) is False


# ---- 动态阈值 ----
def test_dynamic_threshold_by_turnover():
    """高周转阈值高、低周转阈值低（可乐 vs 高端酒）。"""
    assert o.safety_threshold("12") == 5  # 可乐，高周转
    assert o.safety_threshold("5") == 2   # 中周转
    assert o.safety_threshold("1") == 1   # 高端酒，低周转


def test_threshold_config_override_and_log():
    """后台可改阈值且变更留痕。"""
    cfg = o.ThresholdConfig(default_turnover="5")
    assert cfg.get("P1") == 2
    cfg.set("P1", 4, reason="店主要求高周转多备货")
    assert cfg.get("P1") == 4
    assert cfg.change_log[0]["reason"] == "店主要求高周转多备货"


def test_threshold_reject_negative():
    """负阈值拒绝。"""
    cfg = o.ThresholdConfig()
    try:
        cfg.set("P1", -1, reason="乱设")
        assert False, "负阈值应拒绝"
    except ValueError:
        pass


# ---- 低库存禁售 ----
def test_above_threshold_allowed():
    """可用量高于阈值 → 允许售卖。"""
    r = o.block_low_stock(snapshot_qty=10, local_sold=2, threshold=2)
    assert r["allowed"] is True and r["available"] == Decimal("8")


def test_below_threshold_blocked():
    """低于阈值 → 置灰禁售，不产生冲突单。"""
    r = o.block_low_stock(snapshot_qty=10, local_sold=8, threshold=2)
    assert r["allowed"] is False
    assert "阈值" in r["reason"]


def test_stale_snapshot_blocks():
    """快照过期 → 一律禁售（防超卖）。"""
    r = o.block_low_stock(snapshot_qty=10, local_sold=0, threshold=2, stale=True)
    assert r["allowed"] is False and "过期" in r["reason"]


def test_tampered_snapshot_blocks():
    """快照无效 → 一律禁售。"""
    r = o.block_low_stock(snapshot_qty=10, local_sold=0, threshold=2,
                          snapshot_valid=False)
    assert r["allowed"] is False and "签名无效" in r["reason"]


# ---- 联网账实校验 ----
def test_offline_settlement_balanced():
    """离线销售与服务端重算一致 → 账实相符。"""
    r = o.verify_offline_settlement(local_sales=8, server_recompute=8)
    assert r["ok"] is True and r["manual_queue"] is False


def test_offline_settlement_gap_to_queue():
    """账实不符 → 差异进人工队列，不自动抹平。"""
    r = o.verify_offline_settlement(local_sales=9, server_recompute=8)
    assert r["ok"] is False and r["manual_queue"] is True
    assert r["diff"] == Decimal("1")


# ---- M6D 门禁 ----
def test_m6d_gate():
    """三判据全绿才上线离线加固。"""
    g = o.m6d_gate(True, True, True)
    assert g["ok"] is True
    g2 = o.m6d_gate(True, False, True)
    assert g2["ok"] is False
