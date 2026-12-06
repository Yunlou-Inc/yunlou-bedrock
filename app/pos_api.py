"""多租户 Web POS 后端 API：一套部署服务多家店，数据严格隔离。

启动：
    uvicorn app.pos_api:app --host 127.0.0.1 --port 8766

租户识别：所有 /api/* 端点必须带 X-Tenant-Id 头（缺省用 DEFAULT_TENANT 便于演示，
生产应强制从鉴权 token 解析，禁止客户端自报门店来越权——见安全方案）。
    GET  /api/tenants           门店列表
    GET  /api/state             本店商品/库存/会员快照
    POST /api/checkout          本店结算（判据 + 落库 + 租户配置）
    GET  /api/orders            本店最近订单
    GET  /api/order/{no}        本店单笔详情
    GET  /api/config            本店配置（促销/支付/税控/硬件）
    GET  /health                健康检查
    GET  /                      收银页

依赖：app.checkout（判据编排）+ app.store（多租户持久化）+ app.config + app.providers。
不依赖 Odoo。
"""

from fastapi import FastAPI, Header, HTTPException
from fastapi.responses import HTMLResponse
from pydantic import BaseModel
from pathlib import Path

from . import checkout as checkout_mod
from .store import Store
from .config import TenantConfig
from .providers import ProviderRegistry, ProviderNotConfigured, NoopHardwareProvider

app = FastAPI(title="云楼·磐石 Web POS（多租户）", version="2.0")
store = Store()
configs = TenantConfig(store)
providers = ProviderRegistry()
# 演示：一号店/二号店各绑定一个 Noop 硬件 provider（生产换成真机驱动 sdk）
providers.register("hardware", "T1", NoopHardwareProvider())
providers.register("hardware", "T2", NoopHardwareProvider())
_ROOT = Path(__file__).resolve().parent
DEFAULT_TENANT = "T1"  # 演示默认门店；生产必须由鉴权上下文注入


def _tenant(header_value):
    # 完全没传（None）→ 演示默认门店；显式传空串 → 拒绝（fail closed，防串店）。
    if header_value is None:
        return DEFAULT_TENANT
    tid = header_value.strip()
    if not tid:
        raise HTTPException(status_code=400, detail="X-Tenant-Id 不能为空")
    return tid


# ---- 演示种子数据：两家店同条码不同价/不同库存/不同会员，验证隔离 ----------
_SEED = {
    "T1": {
        "products": {
            "6900000000001": {"product_id": "P1", "name": "农夫山泉 550ml", "price": "2.00"},
            "6900000000002": {"product_id": "P2", "name": "康师傅红烧牛肉面", "price": "3.50"},
            "6900000000003": {"product_id": "P3", "name": "双汇火腿肠", "price": "5.00"},
            "6900000000004": {"product_id": "P4", "name": "伊利纯牛奶", "price": "3.00"},
        },
        "stocks": {
            "P1": {"on_hand": "100", "locked": "0", "txns": []},
            "P2": {"on_hand": "80", "locked": "0", "txns": []},
            "P3": {"on_hand": "60", "locked": "0", "txns": []},
            "P4": {"on_hand": "50", "locked": "0", "txns": []},
        },
        "members": {
            "13800138000": {"name": "张三", "balance": "50.00", "txns": []},
            "13900139000": {"name": "李四", "balance": "20.00", "txns": []},
        },
        "promo": {"full_reduction": {"threshold": "30", "reduce": "3"}},
    },
    "T2": {
        "products": {
            "6900000000001": {"product_id": "P1", "name": "农夫山泉 550ml", "price": "2.50"},
            "6900000000002": {"product_id": "P2", "name": "康师傅红烧牛肉面", "price": "4.00"},
        },
        "stocks": {
            "P1": {"on_hand": "30", "locked": "0", "txns": []},
            "P2": {"on_hand": "15", "locked": "0", "txns": []},
        },
        "members": {
            "13800138000": {"name": "张三", "balance": "100.00", "txns": []},
        },
        "promo": {"full_reduction": {"threshold": "20", "reduce": "2"}},
    },
}


def _bootstrap():
    for tid, data in _SEED.items():
        store.register_tenant(tid, "一号店" if tid == "T1" else "二号店")
        store.seed(tid, data["products"], data["stocks"], data["members"])
        configs.put(tid, {"promo_rules": data["promo"]})


_bootstrap()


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
    return {"ok": True, "service": "ylb-web-pos-mt", "version": "2.0"}


@app.get("/api/tenants")
def tenants():
    return {"tenants": store.list_tenants()}


@app.get("/api/state")
def state(x_tenant_id: str | None = Header(default=None, alias="X-Tenant-Id")):
    try:
        return store.snapshot(_tenant(x_tenant_id))
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))


@app.get("/api/config")
def get_config(x_tenant_id: str | None = Header(default=None, alias="X-Tenant-Id")):
    tid = _tenant(x_tenant_id)
    try:
        return configs.get(tid)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))


@app.post("/api/checkout")
def checkout(body: CheckoutIn, x_tenant_id: str | None = Header(default=None, alias="X-Tenant-Id")):
    tid = _tenant(x_tenant_id)
    try:
        state_data = store.load_state(tid)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    cfg = configs.get(tid)

    # 支付方式须在本店启用清单内
    if body.pay_method not in cfg["pay_methods"]:
        raise HTTPException(status_code=400, detail={
            "code": "PAY_METHOD_DISABLED", "message": "本店未启用该支付方式：%s" % body.pay_method
        })

    # 微信收款必须绑定持牌支付 provider（未配置明确拒绝，不伪造成功）
    if body.pay_method == "wechat" and not cfg["payment_provider"]:
        if not providers.configured("payment", tid):
            raise HTTPException(status_code=400, detail={
                "code": "PAY_PROVIDER_NOT_CONFIGURED",
                "message": "本店未绑定持牌支付服务商，禁止微信收款（需先注入 provider）",
            })

    engine = checkout_mod.Checkout(
        state_data["products"], state_data["stocks"], state_data["members"],
        promo_rules=cfg["promo_rules"],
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
            store.commit(tid, result)
        except ValueError as exc:
            raise HTTPException(status_code=409, detail=str(exc))

    # 小票经本店硬件 provider 驱动（演示 Noop；真机由门店配置注入）
    try:
        hw = providers.get("hardware", tid)
        hw.print_receipt(tid, bytes.fromhex(result["receipt_hex"])) if result.get("receipt_hex") else None
        result["hardware"] = "called"
    except ProviderNotConfigured:
        result["hardware"] = "not_configured"  # 小票未打，如实标记
    return result


@app.get("/api/orders")
def orders(x_tenant_id: str | None = Header(default=None, alias="X-Tenant-Id")):
    tid = _tenant(x_tenant_id)
    try:
        return {"tenant_id": tid, "orders": store.list_orders(tid)}
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))


@app.get("/api/order/{order_no}")
def order_detail(order_no: str, x_tenant_id: str | None = Header(default=None, alias="X-Tenant-Id")):
    tid = _tenant(x_tenant_id)
    result = store.get_order(tid, order_no)
    if result is None:
        raise HTTPException(status_code=404, detail="订单不存在（或不属于本店）")
    return result


@app.get("/", response_class=HTMLResponse)
def pos_page():
    """直接打开收银页。"""
    return (_ROOT / "pos.html").read_text(encoding="utf-8")
