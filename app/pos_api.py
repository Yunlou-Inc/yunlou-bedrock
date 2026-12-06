"""Web POS 后端 API：把一笔单闭环暴露成 HTTP，驱动 pos.html。

启动：
    uvicorn app.pos_api:app --host 127.0.0.1 --port 8766

端点：
    GET  /api/state            商品/库存/会员快照
    POST /api/checkout         结算一笔单（全链路判据 + 落库）
    GET  /api/orders           最近订单
    GET  /api/order/{no}       单笔详情（含小票）
    GET  /health               健康检查

依赖：app.checkout（判据编排）+ app.store（SQLite 持久化）。不依赖 Odoo。
"""

from fastapi import FastAPI, HTTPException
from fastapi.responses import HTMLResponse
from pydantic import BaseModel
from pathlib import Path

from . import checkout as checkout_mod
from .store import Store

app = FastAPI(title="云楼·磐石 Web POS", version="1.0")
store = Store()
_ROOT = Path(__file__).resolve().parent

# 种子数据（演示用；生产由商品/会员/库存模块导入）
_SEED_PRODUCTS = {
    "6900000000001": {"product_id": "P1", "name": "农夫山泉 550ml", "price": "2.00"},
    "6900000000002": {"product_id": "P2", "name": "康师傅红烧牛肉面", "price": "3.50"},
    "6900000000003": {"product_id": "P3", "name": "双汇火腿肠", "price": "5.00"},
    "6900000000004": {"product_id": "P4", "name": "伊利纯牛奶", "price": "3.00"},
}
_SEED_STOCKS = {
    "P1": {"on_hand": "100", "locked": "0", "txns": []},
    "P2": {"on_hand": "80", "locked": "0", "txns": []},
    "P3": {"on_hand": "60", "locked": "0", "txns": []},
    "P4": {"on_hand": "50", "locked": "0", "txns": []},
}
_SEED_MEMBERS = {
    "13800138000": {"name": "张三", "balance": "50.00", "txns": []},
    "13900139000": {"name": "李四", "balance": "20.00", "txns": []},
}
store.seed(_SEED_PRODUCTS, _SEED_STOCKS, _SEED_MEMBERS)


class CartItem(BaseModel):
    barcode: str
    qty: float = 1


class CheckoutIn(BaseModel):
    order_no: str
    items: list[CartItem]
    member_phone: str | None = None
    pay_method: str = "wechat"
    external_txn: str | None = None
    paid_amount: str | None = None


@app.get("/health")
def health():
    return {"ok": True, "service": "ylb-web-pos"}


@app.get("/api/state")
def state():
    return store.snapshot()


@app.post("/api/checkout")
def checkout(body: CheckoutIn):
    state_data = store.load_state()
    engine = checkout_mod.Checkout(
        state_data["products"], state_data["stocks"], state_data["members"],
        promo_rules={"full_reduction": {"threshold": "30", "reduce": "3"}},
    )
    cart = [{"barcode": it.barcode, "qty": it.qty} for it in body.items]
    try:
        result = engine.run(
            body.order_no, cart,
            member_phone=body.member_phone,
            pay_method=body.pay_method,
            external_txn=body.external_txn,
            paid_amount=body.paid_amount,
        )
    except checkout_mod.CheckoutError as exc:
        raise HTTPException(status_code=400, detail={"code": exc.code, "message": exc.message})

    if result["ok"]:
        try:
            store.commit(result)
        except ValueError as exc:
            raise HTTPException(status_code=409, detail=str(exc))
    return result


@app.get("/api/orders")
def orders():
    return {"orders": store.list_orders()}


@app.get("/api/order/{order_no}")
def order_detail(order_no: str):
    result = store.get_order(order_no)
    if result is None:
        raise HTTPException(status_code=404, detail="订单不存在")
    return result


@app.get("/", response_class=HTMLResponse)
def pos_page():
    """直接打开收银页。"""
    return (_ROOT / "pos.html").read_text(encoding="utf-8")
