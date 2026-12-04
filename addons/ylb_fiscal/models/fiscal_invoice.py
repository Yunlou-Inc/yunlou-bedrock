"""发票模型（ylb.fiscal.invoice）。

持久化层：调用纯逻辑状态机 fiscal_ledger，服务商交互走 fiscal_provider。
红冲规则由服务商兜底（见 TC-3.3.3）；失败明确返回，不自动放行。
"""

import json

from odoo import api, fields, models

from . import fiscal_ledger as fl
from . import fiscal_provider as fp


class YlbFiscalInvoice(models.Model):
    _name = "ylb.fiscal.invoice"
    _description = "磐石电子发票"
    _order = "id desc"

    name = fields.Char(string="发票记录号", required=True, index=True)
    order_id = fields.Many2one("pos.order", string="关联订单", index=True)
    order_no = fields.Char(string="订单号", related="order_id.ylb_order_no", store=True)
    invoice_no = fields.Char(string="发票号码", index=True, copy=False)
    amount = fields.Float(string="开票金额", required=True)
    tax_amount = fields.Float(string="税额", default=0.0)
    reversed_amount = fields.Float(string="已红冲金额", default=0.0)
    status = fields.Selection(
        [("draft", "草稿"), ("issued", "已开票"), ("partial_reversed", "部分红冲"),
         ("reversed", "已红冲"), ("failed", "开票失败")],
        string="状态", default="draft", index=True,
    )
    reverse_records = fields.Text(string="红冲记录（JSON）", default="[]")
    voucher_status = fields.Selection(
        [("none", "未生成"), ("draft", "草稿"), ("mismatch", "差异挂起")],
        string="凭证状态", default="none",
    )

    _sql_constraints = [
        ("uniq_fiscal_name", "unique(name)", "发票记录号重复"),
    ]

    def _to_ledger(self):
        self.ensure_one()
        return {
            "order_no": self.order_no or self.name,
            "invoice_no": self.invoice_no or "",
            "amount": self.amount,
            "tax_amount": self.tax_amount,
            "status": self.status,
            "reversed_amount": self.reversed_amount,
            "reverse_records": json.loads(self.reverse_records or "[]"),
        }

    def _apply(self, inv):
        self.write({
            "invoice_no": inv.get("invoice_no") or self.invoice_no,
            "status": inv["status"],
            "reversed_amount": inv["reversed_amount"],
            "reverse_records": json.dumps(inv["reverse_records"]),
        })

    @api.model
    def create_invoice(self, order, amount, tax_amount=0.0):
        """订单完成后创建发票草稿（TC-3.3.2）。"""
        inv = fl.new_invoice(order.ylb_order_no or order.name, amount, tax_amount)
        return self.create({
            "name": inv["order_no"],
            "order_id": order.id,
            "amount": inv["amount"],
            "tax_amount": inv["tax_amount"],
            "status": inv["status"],
        })

    def action_issue(self):
        """开票（TC-3.3.2）：调服务商，成功才放行。"""
        self.ensure_one()
        result = fp.issue_invoice({
            "order_no": self.order_no,
            "amount": self.amount,
            "tax_amount": self.tax_amount,
        })
        inv, decision = fl.on_issue(
            self._to_ledger(),
            "success" if result.get("ok") else "failed",
            result.get("invoice_no", ""),
        )
        self._apply(inv)
        return decision  # ok=False 明确不放行（开不出发票不上线）

    def action_reverse(self, amount, reason=""):
        """红冲（TC-3.3.3）：服务商按政策判定是否允许，规则不在本方。"""
        self.ensure_one()
        service = fp.reverse_invoice(self.invoice_no, amount, reason)
        inv, decision = fl.on_reverse(
            self._to_ledger(), amount, service, service.get("reverse_no", "")
        )
        if decision["ok"]:
            self._apply(inv)
        return decision

    def action_build_voucher(self, payment_net):
        """财务凭证串联（TC-3.3.4）：订单→支付→发票→红冲 → 凭证草稿。"""
        self.ensure_one()
        voucher = fl.build_voucher(self._to_ledger(), payment_net, self.order_no)
        self.write({"voucher_status": voucher["status"]})
        # 真实落地：按 voucher['lines'] 生成 account.move 草稿（此处返回草稿供 review）
        return voucher
