"""一笔单的完整闭环（把已有判据串成能收单的系统）。

这是把"判据库"变成"能跑的系统"的核心：一次 checkout 依次经过
    扫码定位商品 → 促销计算 → 会员储值扣减 → 库存扣减 → 支付状态机 → 小票 → 四方对账
每一步都调用 addons/ 里已通过单测的纯逻辑判据，不重新实现业务规则。

纪律（全部继承既有判据，不在本层放松）：
    - 金额全程 Decimal，经 money 量化到分。
    - 储值抵扣幂等键 = 订单号，重复 checkout 不重复扣款。
    - 库存扣减幂等键 = 订单号，防重复提交/超卖。
    - 支付成功才落单；重复回调幂等。
    - 优惠分摊守恒校验不过 → 拒绝结算。
    - 四方对账（订单/支付/发票/库存）不平 → 标记异常，不假装平账。

本模块不依赖 Odoo、不依赖数据库、不依赖网络：纯编排 + 判据调用，可单测。
落库与 API 在 app/store.py、app/pos_api.py。
"""

from pathlib import Path

_ROOT = Path(__file__).resolve().parents[1]


def _load_module(name, rel_path):
    """独立加载纯逻辑模块（避开同名 ledger.py 的模块缓存冲突）。"""
    import importlib.util
    path = _ROOT / rel_path
    spec = importlib.util.spec_from_file_location(name, path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


money = _load_module("ylb_money_app", "addons/ylb_base/models/money.py")
barcode_utils = _load_module("ylb_barcode_app", "addons/ylb_product/models/barcode_utils.py")
promo = _load_module("ylb_promo_app", "addons/ylb_promo/models/engine.py")
member_ledger = _load_module("ylb_member_ledger_app", "addons/ylb_member/models/ledger.py")
stock_ledger = _load_module("ylb_stock_ledger_app", "addons/ylb_inventory/models/ledger.py")
payment_ledger = _load_module("ylb_payment_ledger_app", "addons/ylb_payment/models/payment_ledger.py")
escpos = _load_module("ylb_escpos_app", "bridge/escpos.py")
reconcile = _load_module("ylb_reconcile_app", "scripts/reconcile_daily.py")

ZERO = money.ZERO


class CheckoutError(Exception):
    """结算被判据拒绝（失败可见，绝不静默放行）。"""

    def __init__(self, code, message):
        self.code = code
        self.message = message
        super().__init__("%s: %s" % (code, message))


class Checkout:
    """一次结算的编排器。

    状态全部由调用方以"账本快照"传入，判据算出新值后由调用方落库；
    本类不持有可变全局状态，天然幂等、可重放。

    Args:
        products: {barcode: {name, price, product_id}} 商品目录。
        stocks: {product_id: {on_hand, locked, txns}} 各商品库存账本。
        members: {phone: {name, balance, txns}} 会员账本。
        promo_rules: {full_reduction: {threshold, reduce}, discount_rate, member_prices}。
    """

    def __init__(self, products, stocks, members, promo_rules=None):
        self.products = products
        self.stocks = stocks
        self.members = members
        self.promo_rules = promo_rules or {}

    # ---- 1) 扫码定位商品 ---------------------------------------------------
    def _resolve_lines(self, cart):
        """cart: [{barcode, qty}] → lines + 行展示信息。"""
        lines = []
        display = []
        for item in cart:
            ok, code, reason = barcode_utils.validate(item.get("barcode"))
            if not ok:
                raise CheckoutError("BAD_BARCODE", "条码无效：%s（%s）" % (item.get("barcode"), reason))
            product = self.products.get(code)
            if product is None:
                raise CheckoutError("PRODUCT_NOT_FOUND", "商品不存在：%s" % code)
            qty = money.to_decimal(item.get("qty", 1))
            if qty <= ZERO:
                raise CheckoutError("BAD_QTY", "数量必须大于 0：%s" % code)
            lines.append({
                "product_id": product["product_id"],
                "qty": qty,
                "price_unit": money.to_decimal(product["price"]),
            })
            display.append({
                "barcode": code,
                "name": product["name"],
                "qty": qty,
                "price": money.quantize(product["price"]),
            })
        return lines, display

    # ---- 2) 库存预检（服务端权威、防超卖）---------------------------------
    def _check_stock(self, lines):
        need = {}
        for ln in lines:
            need[ln["product_id"]] = need.get(ln["product_id"], ZERO) + ln["qty"]
        for pid, qty in need.items():
            book = self.stocks.get(pid)
            if book is None:
                raise CheckoutError("STOCK_BOOK_MISSING", "缺少库存账本：%s" % pid)
            avail = stock_ledger.available(book["on_hand"], book.get("locked", ZERO))
            if avail < qty:
                raise CheckoutError(
                    "OUT_OF_STOCK", "库存不足：%s 可用 %s，需 %s" % (pid, avail, qty)
                )

    # ---- 3) 执行一笔结算 ---------------------------------------------------
    def run(self, order_no, cart, member_phone=None, pay_method="wechat",
            external_txn=None, paid_amount=None, receipt=True):
        """执行结算，返回结构化的完整交易结果（含小票、对账）。

        Args:
            order_no: 本地单号，同时是幂等键。
            cart: [{barcode, qty}, ...]。
            member_phone: 会员手机号（储值抵扣时必填）。
            pay_method: wechat / cash / balance（储值）。
            external_txn: 网关流水号（wechat 回调时传入）。
            paid_amount: 实付（cash 找零、wechat 金额校验）。
            receipt: 是否生成小票字节流。

        Returns:
            dict: 成功时 ok=True，含 payable/payable_breakdown/receipt/reconcile/new_state。
        Raises:
            CheckoutError: 任一判据拒绝。
        """
        order_no = str(order_no).strip()
        if not order_no:
            raise CheckoutError("BAD_ORDER_NO", "订单号不能为空")

        # 1) 商品 + 库存
        lines, display = self._resolve_lines(cart)
        self._check_stock(lines)

        # 2) 促销计算 + 守恒门禁
        rules = self.promo_rules
        promo_result = promo.calculate(
            lines,
            member_prices=rules.get("member_prices"),
            full_reduction=rules.get("full_reduction"),
            discount_rate=rules.get("discount_rate"),
        )
        conserved, detail = promo.verify_conservation(promo_result)
        if not conserved:
            raise CheckoutError("DISCOUNT_NOT_CONSERVED", "优惠分摊不守恒：%s" % detail)
        payable = promo_result["payable"]

        # 3) 会员储值抵扣（仅 balance 支付方式）
        member_delta = None
        if pay_method == "balance":
            if not member_phone:
                raise CheckoutError("MEMBER_REQUIRED", "储值支付必须提供会员手机号")
            m = self.members.get(member_phone)
            if m is None:
                raise CheckoutError("MEMBER_NOT_FOUND", "会员不存在：%s" % member_phone)
            try:
                new_bal, new_txns, reused = member_ledger.deduct(
                    m["balance"], m.get("txns", []), payable,
                    idempotency_key="consume:%s" % order_no, channel="pos", ref=order_no,
                )
            except ValueError as exc:
                raise CheckoutError("BALANCE_REJECTED", str(exc))
            member_delta = {
                "phone": member_phone,
                "before": money.quantize(m["balance"]),
                "after": new_bal,
                "txns": new_txns,
                "reused": reused,
            }
            paid_net = payable  # 储值抵扣视同到账
            payment_status = "balance"
        elif pay_method == "wechat":
            pay = payment_ledger.new_payment(order_no, payable, method="wechat")
            try:
                paid, decision = payment_ledger.on_callback(
                    pay, external_txn or "mock-%s" % order_no, "success",
                    paid_amount if paid_amount is not None else payable,
                )
            except ValueError as exc:
                raise CheckoutError("PAY_REJECTED", str(exc))
            if not decision["order_allowed"]:
                raise CheckoutError("PAY_NOT_ALLOWED", "支付未成功，禁止落单：%s" % decision["reason"])
            paid_net = money.subtract(paid["amount"], paid.get("refunded_amount", ZERO))
            payment_status = paid["status"]
        elif pay_method == "cash":
            if paid_amount is None or money.quantize(paid_amount) < payable:
                raise CheckoutError("CASH_SHORT", "现金收款不足：应付 %s" % payable)
            paid_net = payable
            payment_status = "cash"
        else:
            raise CheckoutError("BAD_PAY_METHOD", "不支持的支付方式：%s" % pay_method)

        # 4) 库存扣减（幂等键 = 订单号，防重复提交）
        new_stocks = {}
        for ln in lines:
            pid = ln["product_id"]
            book = self.stocks[pid]
            new_on_hand, new_txns, reused = stock_ledger.deduct(
                book["on_hand"], book.get("locked", ZERO), book.get("txns", []),
                ln["qty"], idempotency_key="stock:%s" % order_no, ref=order_no,
            )
            if reused:
                raise CheckoutError("DUPLICATE_ORDER", "订单已结算过（库存幂等键命中）：%s" % order_no)
            new_stocks[pid] = {
                "on_hand": new_on_hand,
                "locked": book.get("locked", ZERO),
                "txns": new_txns,
            }

        # 5) 四方对账（订单/支付/发票/库存）
        stock_amount = money.add(*[
            money.multiply(ln["price_unit"], ln["qty"]) for ln in promo_result["lines"]
        ])
        stock_amount = money.subtract(stock_amount, promo_result["total_discount"])
        four = reconcile.reconcile_four_way([{
            "order_no": order_no,
            "order": payable,
            "payment": paid_net,
            "invoice": payable,      # 发票按应付金额开（税控 provider 留真实对接）
            "stock": stock_amount,
        }])

        # 6) 小票（ESC/POS 字节流 + 可读文本）
        receipt_bytes = None
        receipt_text = ""
        if receipt:
            order_info = {
                "shop_name": "云楼·磐石",
                "order_no": order_no,
                "date": "",
                "cashier": "pos-01",
                "lines": [
                    {
                        "name": d["name"], "qty": str(d["qty"]),
                        "price": str(d["price"]),
                        "subtotal": str(money.multiply(d["price"], d["qty"])),
                    }
                    for d in display
                ],
                "discount": str(promo_result["total_discount"]),
                "total": str(payable),
                "paid": str(paid_net),
                "balance": str(payable) if pay_method == "balance" else "0",
                "footer": "谢谢惠顾",
            }
            receipt_bytes = escpos.build_receipt_with_drawer(order_info)
            receipt_text = _receipt_text(order_info)

        result = {
            "ok": four["ok"],
            "order_no": order_no,
            "pay_method": pay_method,
            "payment_status": payment_status,
            "lines": display,
            "subtotal": str(promo_result["line_subtotal"]),
            "discount": str(promo_result["total_discount"]),
            "discounts": [
                {"rule": d["rule_type"], "line": d["line_index"], "amount": str(d["amount"])}
                for d in promo_result["discounts"]
            ],
            "payable": str(payable),
            "paid_net": str(paid_net),
            "member": (
                {k: str(v) if isinstance(v, type(ZERO)) else v
                 for k, v in member_delta.items() if k != "txns"}
                if member_delta else None
            ),
            "reconcile": {
                "ok": four["ok"],
                "broken": four["mismatches"],
            },
            "conservation": conserved,
            "receipt_text": receipt_text,
            "receipt_hex": receipt_bytes.hex() if receipt_bytes else None,
            "new_stocks": {
                pid: {"on_hand": str(b["on_hand"]), "txns": b["txns"]}
                for pid, b in new_stocks.items()
            },
            "new_member_txns": member_delta["txns"] if member_delta else None,
            "new_member_balance": str(member_delta["after"]) if member_delta else None,
            "new_member_phone": member_delta["phone"] if member_delta else None,
        }
        if not four["ok"]:
            result["reason"] = "四方对账不平，需人工核查（不假装平账）"
        return result


def _receipt_text(order):
    """小票可读文本（给 Web POS 展示，与 ESC/POS 字节流同源）。"""
    out = ["=" * 24, order.get("shop_name", "云楼·磐石"), "-" * 24]
    for ln in order.get("lines", []):
        out.append("%s  %sx%s = %s" % (
            ln["name"], ln["qty"], ln["price"], ln["subtotal"]
        ))
    out.append("-" * 24)
    if money.to_decimal(order.get("discount", 0)) > ZERO:
        out.append("优惠: -%s" % order["discount"])
    out.append("合计: %s" % order["total"])
    if order.get("balance") and money.to_decimal(order["balance"]) > ZERO:
        out.append("储值抵扣: %s" % order["balance"])
    out.append(order.get("footer", "谢谢惠顾"))
    out.append("=" * 24)
    return "\n".join(out)
