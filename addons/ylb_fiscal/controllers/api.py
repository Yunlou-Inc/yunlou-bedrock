"""发票对外接口（TC-3.3.2/3.3.3）：开票、红冲、合规结果回写。

    POST /ylb/api/fiscal/issue   开票
    POST /ylb/api/fiscal/reverse 红冲（服务商判定规则）
"""

from odoo import http
from odoo.http import request


class YlbFiscalApi(http.Controller):

    @http.route("/ylb/api/fiscal/issue", type="json", auth="user", methods=["POST"])
    def fiscal_issue(self, invoice_id, **kw):
        invoice = request.env["ylb.fiscal.invoice"].sudo().browse(invoice_id)
        if not invoice.exists():
            return {"ok": False, "error": "发票记录不存在"}
        decision = invoice.action_issue()
        return decision

    @http.route("/ylb/api/fiscal/reverse", type="json", auth="user", methods=["POST"])
    def fiscal_reverse(self, invoice_id, amount, reason="", **kw):
        invoice = request.env["ylb.fiscal.invoice"].sudo().browse(invoice_id)
        if not invoice.exists():
            return {"ok": False, "error": "发票记录不存在"}
        decision = invoice.action_reverse(amount, reason)
        return decision
