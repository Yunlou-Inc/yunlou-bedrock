"""闭环结算单测：验证一笔单能真正跑通并对账归零。"""

import importlib.util
from decimal import Decimal
from pathlib import Path

import pytest

_ROOT = Path(__file__).resolve().parents[1]
_spec = importlib.util.spec_from_file_location("co", _ROOT / "app" / "checkout.py")
co = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(co)


def _fixture():
    products = {
        "6900000000001": {"product_id": "P1", "name": "农夫山泉", "price": "2.00"},
        "6900000000002": {"product_id": "P2", "name": "康师傅面", "price": "3.50"},
    }
    stocks = {
        "P1": {"on_hand": Decimal("100"), "locked": Decimal("0"), "txns": []},
        "P2": {"on_hand": Decimal("50"), "locked": Decimal("0"), "txns": []},
    }
    members = {
        "13800138000": {
            "name": "张三", "balance": Decimal("50.00"), "txns": []
        }
    }
    return co.Checkout(products, stocks, members, promo_rules={})


def test_wechat_checkout_reconciles_zero():
    """微信支付一笔：三方金额相等、对账 ok、库存已扣。"""
    c = _fixture()
    r = c.run("SO001", [
        {"barcode": "6900000000001", "qty": 2},
        {"barcode": "6900000000002", "qty": 1},
    ], pay_method="wechat", external_txn="WX111")
    assert r["ok"] is True
    assert r["payable"] == "7.50"
    assert r["paid_net"] == "7.50"
    assert r["reconcile"]["ok"] is True
    assert r["reconcile"]["broken"] == []
    assert r["new_stocks"]["P1"]["on_hand"] == "98.00"
    assert r["new_stocks"]["P2"]["on_hand"] == "49.00"
    assert r["receipt_hex"]  # 小票字节流已生成
    assert "合计: 7.50" in r["receipt_text"]


def test_balance_checkout_deducts_member():
    """储值支付：余额正确扣减、流水写入、幂等键为订单号。"""
    c = _fixture()
    r = c.run("SO002", [{"barcode": "6900000000002", "qty": 2}],
              member_phone="13800138000", pay_method="balance")
    assert r["ok"] is True
    assert r["payable"] == "7.00"
    assert r["member"]["before"] == "50.00"
    assert r["member"]["after"] == "43.00"
    assert r["new_member_txns"][-1]["type"] == "consume"
    assert r["new_member_txns"][-1]["idempotency_key"] == "consume:SO002"


def test_balance_insufficient_rejected():
    """余额不足 → 明确拒绝，不假装成功。"""
    c = _fixture()
    c.members["13800138000"]["balance"] = Decimal("1.00")
    with pytest.raises(co.CheckoutError) as e:
        c.run("SO003", [{"barcode": "6900000000002", "qty": 2}],
              member_phone="13800138000", pay_method="balance")
    assert e.value.code == "BALANCE_REJECTED"
    assert "余额" in e.value.message


def test_out_of_stock_rejected():
    """库存不足 → 拒绝，防超卖。"""
    c = _fixture()
    c.stocks["P1"]["on_hand"] = Decimal("1")
    with pytest.raises(co.CheckoutError) as e:
        c.run("SO004", [{"barcode": "6900000000001", "qty": 5}], pay_method="wechat")
    assert e.value.code == "OUT_OF_STOCK"


def test_promo_full_reduction_conserved():
    """满减促销：应付正确、守恒通过、四方对账归零。"""
    products = {"6900000000001": {"product_id": "P1", "name": "水", "price": "10.00"}}
    stocks = {"P1": {"on_hand": Decimal("100"), "locked": Decimal("0"), "txns": []}}
    c = co.Checkout(products, stocks, {},
                    promo_rules={"full_reduction": {"threshold": "50", "reduce": "5"}})
    r = c.run("SO005", [{"barcode": "6900000000001", "qty": 6}], pay_method="wechat")
    assert r["ok"] is True
    assert r["payable"] == "55.00"
    assert r["conservation"] is True
    assert r["reconcile"]["ok"] is True


def test_duplicate_order_rejected():
    """重复订单号 → 库存幂等键命中，拒绝重复扣减。"""
    c = _fixture()
    cart = [{"barcode": "6900000000001", "qty": 1}]
    r1 = c.run("SO006", cart, pay_method="wechat")
    c.stocks["P1"] = {"on_hand": Decimal(r1["new_stocks"]["P1"]["on_hand"]),
                      "locked": Decimal("0"), "txns": r1["new_stocks"]["P1"]["txns"]}
    with pytest.raises(co.CheckoutError) as e:
        c.run("SO006", cart, pay_method="wechat")
    assert e.value.code == "DUPLICATE_ORDER"


def test_cash_change():
    """现金支付：实付足够即可落单。"""
    c = _fixture()
    r = c.run("SO007", [{"barcode": "6900000000001", "qty": 1}],
              pay_method="cash", paid_amount="10.00")
    assert r["ok"] is True
    assert r["payable"] == "2.00"


def test_bad_barcode_rejected():
    """非法条码 → 拒绝。"""
    c = _fixture()
    with pytest.raises(co.CheckoutError) as e:
        c.run("SO008", [{"barcode": "!!!", "qty": 1}], pay_method="wechat")
    assert e.value.code == "BAD_BARCODE"


def test_pay_fail_blocks_order():
    """支付失败路径（金额不足校验）→ 拒绝落单。"""
    c = _fixture()
    with pytest.raises(co.CheckoutError):
        c.run("SO009", [{"barcode": "6900000000001", "qty": 1}],
              pay_method="wechat", paid_amount="1.00")
