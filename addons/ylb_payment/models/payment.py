"""支付记录模型（ylb.payment）。

持久化层：调用纯逻辑状态机 payment_ledger 得到新状态与决策，在同一事务写回。
合规红线：本模块不碰资金池，网关交互封装在 provider 抽象里（下方 _gateway_*）。

字段对齐 11 号 2.3：external_txn / status / reconciled；本模块再补金额/渠道/幂等/退款额。
"""

from odoo import api, fields, models

from . import payment_ledger as pl


class YlbPayment(models.Model):
    _name = "ylb.payment"
    _description = "磐石支付记录"
    _order = "id desc"

    name = fields.Char(string="支付单号", required=True, index=True)
    order_id = fields.Many2one("pos.order", string="关联订单", index=True)
    amount = fields.Float(string="应付金额", required=True)
    refunded_amount = fields.Float(string="已退款金额", default=0.0)
    method = fields.Selection(
        [("wechat", "微信"), ("alipay", "支付宝"), ("unionpay", "云闪付"),
         ("balance", "储值抵扣"), ("cash", "现金")],
        string="支付方式", default="wechat",
    )
    external_txn = fields.Char(string="网关流水号", index=True, copy=False)
    status = fields.Selection(
        [("pending", "待支付"), ("success", "成功"), ("failed", "失败"),
         ("unknown", "待查单"), ("refunded", "已退款")],
        string="状态", default="pending", index=True,
    )
    reconciled = fields.Boolean(string="已对账", default=False)
    idempotency_key = fields.Char(string="幂等键", index=True, copy=False)
    refund_txns = fields.Text(string="退款流水（JSON）", default="[]")

    _sql_constraints = [
        ("uniq_payment_name", "unique(name)", "支付单号重复"),
        ("uniq_payment_external", "unique(external_txn)", "网关流水号重复，疑似重复支付"),
    ]

    def _to_ledger(self):
        """ORM 记录 → 纯逻辑 dict。"""
        self.ensure_one()
        return {
            "out_trade_no": self.name,
            "external_txn": self.external_txn or "",
            "amount": self.amount,
            "method": self.method,
            "status": self.status,
            "refunded_amount": self.refunded_amount,
            "idempotency_key": self.idempotency_key or self.name,
        }

    def _apply(self, p):
        """纯逻辑 dict → 写回 ORM。"""
        self.write({
            "external_txn": p.get("external_txn") or self.external_txn,
            "status": p["status"],
            "refunded_amount": p["refunded_amount"],
        })

    @api.model
    def create_payment(self, order, amount, method="wechat"):
        """为订单创建待支付记录（TC-3.2.2）。"""
        p = pl.new_payment(order.name, amount, method)
        return self.create({
            "name": p["out_trade_no"],
            "order_id": order.id,
            "amount": p["amount"],
            "method": method,
            "status": p["status"],
            "idempotency_key": p["idempotency_key"],
        })

    def on_callback(self, external_txn, result, paid_amount=None):
        """支付回调（TC-3.2.3，已验签后调用）。

        成功才提交订单（order_allowed），失败不落单，重复回调幂等。
        """
        self.ensure_one()
        p, decision = pl.on_callback(
            self._to_ledger(), external_txn, result, paid_amount
        )
        if not decision["reused"]:
            self._apply(p)
            if decision["order_allowed"] and self.order_id:
                # 支付成功才落单：把订单推进到 paid
                self.order_id.sudo().write({"state": "paid"})
        return decision

    def on_timeout(self):
        """超时查单（TC-3.2.4）：转 unknown，挂人工。"""
        self.ensure_one()
        p, decision = pl.on_timeout(self._to_ledger())
        if decision["manual_queue"]:
            self._apply(p)
        return decision

    def on_query_result(self, result, external_txn=""):
        """查单结果回写（TC-3.2.4）。"""
        self.ensure_one()
        p, decision = pl.on_query_result(self._to_ledger(), result, external_txn)
        if decision["changed"]:
            self._apply(p)
            if decision["order_allowed"] and self.order_id:
                self.order_id.sudo().write({"state": "paid"})
        return decision

    def refund(self, amount, refund_txn):
        """退款（TC-3.2.6）：写退款流水，全额退款转 refunded。

        返回决策含 need_fiscal_reverse，由调用方触发税控红冲（TC-3.3.3）。
        """
        import json

        self.ensure_one()
        p, decision = pl.on_refund(self._to_ledger(), amount, refund_txn)
        self._apply(p)
        logs = json.loads(self.refund_txns or "[]")
        logs.append({"txn": refund_txn, "amount": float(p["refunded_amount"])})
        self.write({"refund_txns": json.dumps(logs)})
        if self.order_id and p["status"] == pl.STATUS_REFUNDED:
            self.order_id.sudo().write({"state": "cancel"})
        return decision
