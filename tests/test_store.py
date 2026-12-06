"""持久化闭环单测：结算→落库→重载账本→余额库存一致。"""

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


def test_checkout_persists_and_reload():
    """结算落库后重新加载账本：库存、余额与结算结果一致。"""
    with tempfile.TemporaryDirectory() as td:
        store = st_mod.Store(str(Path(td) / "t.db"))
        products, stocks, members = _seed()
        store.seed(products, stocks, members)

        state = store.load_state()
        engine = co.Checkout(state["products"], state["stocks"], state["members"])
        result = engine.run("SO100", [{"barcode": "6900000000001", "qty": 3}],
                            member_phone="13800138000", pay_method="balance")
        assert result["ok"] is True
        store.commit(result)

        state2 = store.load_state()
        assert state2["stocks"]["P1"]["on_hand"] == Decimal("7")
        assert state2["members"]["13800138000"]["balance"] == Decimal("44.00")
        assert store.get_order("SO100")["payable"] == "6.00"
        assert len(store.list_orders()) == 1


def test_duplicate_order_blocked_at_store():
    """库层幂等兜底：重复订单号被主键约束拦截。"""
    with tempfile.TemporaryDirectory() as td:
        store = st_mod.Store(str(Path(td) / "t.db"))
        products, stocks, members = _seed()
        store.seed(products, stocks, members)
        state = store.load_state()
        engine = co.Checkout(state["products"], state["stocks"], state["members"])
        result = engine.run("SO101", [{"barcode": "6900000000001", "qty": 1}],
                            pay_method="wechat")
        store.commit(result)
        # 用同一 result 再提交 → 主键冲突
        try:
            store.commit(result)
        except ValueError as exc:
            assert "幂等" in str(exc)
        else:
            assert False, "重复订单未被拦截"


def test_snapshot():
    """快照含商品/库存/可用量/会员余额。"""
    with tempfile.TemporaryDirectory() as td:
        store = st_mod.Store(str(Path(td) / "t.db"))
        products, stocks, members = _seed()
        store.seed(products, stocks, members)
        snap = store.snapshot()
        assert snap["products"][0]["name"] == "水"
        assert snap["stocks"]["P1"]["available"] == "10"
        assert snap["members"]["13800138000"]["balance"] == "50"
