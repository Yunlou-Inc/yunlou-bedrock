"""多租户持久化单测：租户隔离 + 结算落库 + 幂等兜底。"""

import importlib.util
import tempfile
from decimal import Decimal
from pathlib import Path

_ROOT = Path(__file__).resolve().parents[1]


def _load(name, rel):
    spec = importlib.util.spec_from_file_location(name, _ROOT / rel)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


co = _load("co_store_test", "app/checkout.py")
st_mod = _load("st_store_test", "app/store.py")


def _seed():
    return (
        {"6900000000001": {"product_id": "P1", "name": "水", "price": "2.00"}},
        {"P1": {"on_hand": Decimal("10"), "locked": Decimal("0"), "txns": []}},
        {"13800138000": {"name": "张三", "balance": Decimal("50"), "txns": []}},
    )


def _new_store(td):
    store = st_mod.Store(str(Path(td) / "t.db"))
    store.register_tenant("T1", "一号店")
    return store


def test_checkout_persists_and_reload():
    """结算落库后重新加载账本：库存、余额与结算结果一致。"""
    with tempfile.TemporaryDirectory() as td:
        store = _new_store(td)
        products, stocks, members = _seed()
        store.seed("T1", products, stocks, members)

        state = store.load_state("T1")
        engine = co.Checkout(state["products"], state["stocks"], state["members"])
        result = engine.run("SO100", [{"barcode": "6900000000001", "qty": 3}],
                            member_phone="13800138000", pay_method="balance")
        assert result["ok"] is True
        store.commit("T1", result)

        state2 = store.load_state("T1")
        assert state2["stocks"]["P1"]["on_hand"] == Decimal("7")
        assert state2["members"]["13800138000"]["balance"] == Decimal("44.00")
        assert store.get_order("T1", "SO100")["payable"] == "6.00"
        assert len(store.list_orders("T1")) == 1


def test_duplicate_order_blocked_at_store():
    """库层幂等兜底：同租户重复订单号被主键约束拦截。"""
    with tempfile.TemporaryDirectory() as td:
        store = _new_store(td)
        products, stocks, members = _seed()
        store.seed("T1", products, stocks, members)
        state = store.load_state("T1")
        engine = co.Checkout(state["products"], state["stocks"], state["members"])
        result = engine.run("SO101", [{"barcode": "6900000000001", "qty": 1}],
                            pay_method="wechat")
        store.commit("T1", result)
        try:
            store.commit("T1", result)
        except ValueError as exc:
            assert "幂等" in str(exc)
        else:
            assert False, "重复订单未被拦截"


def test_snapshot_has_tenant():
    """快照标注租户号，便于页面核对当前门店。"""
    with tempfile.TemporaryDirectory() as td:
        store = _new_store(td)
        products, stocks, members = _seed()
        store.seed("T1", products, stocks, members)
        snap = store.snapshot("T1")
        assert snap["tenant_id"] == "T1"
        assert snap["products"][0]["name"] == "水"
        assert snap["stocks"]["P1"]["available"] == "10"
        assert snap["members"]["13800138000"]["balance"] == "50"


# ---- 多租户隔离（可复制产品的定义性判据）----------------------------------

def test_tenant_data_isolated():
    """两家店同条码不同价、同手机号不同余额，数据互不可见。"""
    with tempfile.TemporaryDirectory() as td:
        store = st_mod.Store(str(Path(td) / "t.db"))
        store.register_tenant("T1", "一号店")
        store.register_tenant("T2", "二号店")
        # 一号店：水 2.00，库存 10，张三余额 50
        store.seed("T1",
                   {"6900000000001": {"product_id": "P1", "name": "水", "price": "2.00"}},
                   {"P1": {"on_hand": Decimal("10"), "locked": Decimal("0"), "txns": []}},
                   {"13800138000": {"name": "张三", "balance": Decimal("50"), "txns": []}})
        # 二号店：同条码但水 3.00，库存 5，同手机号余额 20
        store.seed("T2",
                   {"6900000000001": {"product_id": "P1", "name": "水", "price": "3.00"}},
                   {"P1": {"on_hand": Decimal("5"), "locked": Decimal("0"), "txns": []}},
                   {"13800138000": {"name": "张三", "balance": Decimal("20"), "txns": []}})

        s1 = store.load_state("T1")
        s2 = store.load_state("T2")
        assert s1["products"]["6900000000001"]["price"] == Decimal("2.00")
        assert s2["products"]["6900000000001"]["price"] == Decimal("3.00")
        assert s1["stocks"]["P1"]["on_hand"] == Decimal("10")
        assert s2["stocks"]["P1"]["on_hand"] == Decimal("5")
        assert s1["members"]["13800138000"]["balance"] == Decimal("50")
        assert s2["members"]["13800138000"]["balance"] == Decimal("20")

        # 一号店结算 3 瓶 → 库存 7、余额 44；二号店不变
        eng = co.Checkout(s1["products"], s1["stocks"], s1["members"])
        r = eng.run("SO-T1-1", [{"barcode": "6900000000001", "qty": 3}],
                    member_phone="13800138000", pay_method="balance")
        assert r["ok"] is True
        store.commit("T1", r)
        assert store.load_state("T1")["stocks"]["P1"]["on_hand"] == Decimal("7")
        assert store.load_state("T2")["stocks"]["P1"]["on_hand"] == Decimal("5")
        assert store.load_state("T2")["members"]["13800138000"]["balance"] == Decimal("20")


def test_same_order_no_across_tenants_allowed():
    """订单号是租户内唯一，不是全局唯一：两家店可各用 SO1001。"""
    with tempfile.TemporaryDirectory() as td:
        store = st_mod.Store(str(Path(td) / "t.db"))
        store.register_tenant("T1", "一号店")
        store.register_tenant("T2", "二号店")
        for tid in ("T1", "T2"):
            store.seed(tid,
                       {"6900000000001": {"product_id": "P1", "name": "水", "price": "2.00"}},
                       {"P1": {"on_hand": Decimal("10"), "locked": Decimal("0"), "txns": []}}, {})
            s = store.load_state(tid)
            eng = co.Checkout(s["products"], s["stocks"], s["members"])
            r = eng.run("SO1001", [{"barcode": "6900000000001", "qty": 1}], pay_method="cash",
                        paid_amount="2.00")
            store.commit(tid, r)
        assert store.get_order("T1", "SO1001") is not None
        assert store.get_order("T2", "SO1001") is not None
        assert store.get_order("T1", "SO1001")["payable"] == \
            store.get_order("T2", "SO1001")["payable"]


def test_missing_tenant_rejected_fail_closed():
    """缺租户号一律拒绝，绝不退回"查全部"（fail closed 防串店）。"""
    with tempfile.TemporaryDirectory() as td:
        store = _new_store(td)
        products, stocks, members = _seed()
        store.seed("T1", products, stocks, members)
        for call in (
            lambda: store.load_state(""),
            lambda: store.load_state(None),
            lambda: store.snapshot(""),
            lambda: store.list_orders(None),
            lambda: store.get_order("", "SO100"),
        ):
            try:
                call()
            except ValueError as exc:
                assert "tenant" in str(exc)
            else:
                assert False, "空租户号未被拒绝"


def test_unregistered_tenant_cannot_seed_or_write():
    """未注册租户禁止写入业务表（防越权建数据）。"""
    with tempfile.TemporaryDirectory() as td:
        store = _new_store(td)
        try:
            store.seed("T999", {}, {}, {})
        except ValueError as exc:
            assert "未注册" in str(exc)
        else:
            assert False, "未注册租户仍可写入"


def test_disabled_tenant_rejected():
    """停用租户禁止读写（总部可一键关店）。"""
    with tempfile.TemporaryDirectory() as td:
        store = st_mod.Store(str(Path(td) / "t.db"))
        store.register_tenant("T1", "停业店", active=False)
        try:
            store.load_state("T1")
        except ValueError as exc:
            assert "停用" in str(exc)
        else:
            assert False, "停用租户仍可读"
