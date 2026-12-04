"""支付对外接口（TC-3.2.2/3.2.3/3.2.4/3.2.6）。

    POST /ylb/api/payment/notify   异步回调（验签 → 更新状态 → 成功才落单）
    POST /ylb/api/payment/query    查单（超时兜底）
    POST /ylb/api/payment/refund   退款（触发红冲联动）

合规：回调必须验签；不验签不放行（防伪造回调，见 28 号安全方案）。
"""

import json

from odoo import http
from odoo.http import request


class YlbPaymentApi(http.Controller):

    def _verify_sign(self, payload, sign, external_txn):
        """回调验签（TC-3.2.3）。

        真实验签用服务商公钥/密钥，从环境变量读取，绝不入库（28 号）。
        这里定义契约：验签失败返回 False，controller 明确拒绝。
        落地时由支付 provider 提供实现（见 payment_provider.py）。
        """
        from ..models import payment_provider

        return payment_provider.verify_callback_sign(payload, sign, external_txn)

    @http.route("/ylb/api/payment/notify", type="http", auth="public",
                methods=["POST"], csrf=False)
    def payment_notify(self, **kw):
        """异步回调：验签 → 幂等更新 → 成功才落单。"""
        raw = request.httprequest.get_data(as_text=True)
        try:
            data = json.loads(raw)
        except (ValueError, TypeError):
            return "BAD_REQUEST"

        sign = data.get("sign", "")
        external_txn = data.get("external_txn", "")
        if not self._verify_sign(data, sign, external_txn):
            # 验签失败明确拒绝，不落单（合规红线）
            return "SIGN_INVALID"

        out_trade_no = data.get("out_trade_no", "")
        payment = request.env["ylb.payment"].sudo().search(
            [("name", "=", out_trade_no)], limit=1
        )
        if not payment:
            return "ORDER_NOT_FOUND"

        result = "success" if str(data.get("result", "")).lower() in (
            "success", "paid", "0"
        ) else "failed"
        paid_amount = data.get("amount")
        try:
            decision = payment.on_callback(external_txn, result, paid_amount)
        except ValueError:
            return "STATE_CONFLICT"
        return "SUCCESS" if decision["order_allowed"] or decision["reused"] else "FAIL"

    @http.route("/ylb/api/payment/query", type="json", auth="user", methods=["POST"])
    def payment_query(self, payment_id, **kw):
        """查单兜底（TC-3.2.4）：调服务商查单接口，回写真实结果。"""
        from ..models import payment_provider

        payment = request.env["ylb.payment"].sudo().browse(payment_id)
        if not payment.exists():
            return {"ok": False, "error": "支付记录不存在"}
        if payment.status == "pending":
            payment.on_timeout()
        gateway = payment_provider.query_payment(payment.name, payment.external_txn)
        if gateway.get("found"):
            payment.on_query_result(gateway["result"], gateway.get("external_txn", ""))
        return {
            "ok": True,
            "status": payment.status,
            "result": gateway,
        }

    @http.route("/ylb/api/payment/refund", type="json", auth="user", methods=["POST"])
    def payment_refund(self, payment_id, amount, **kw):
        """退款（TC-3.2.6）：原路退回 + 触发红冲。"""
        from ..models import payment_provider

        payment = request.env["ylb.payment"].sudo().browse(payment_id)
        if not payment.exists():
            return {"ok": False, "error": "支付记录不存在"}
        refund = payment_provider.refund_payment(
            payment.external_txn, amount, payment.name
        )
        if not refund.get("ok"):
            # 失败可见：不静默吞掉
            return {"ok": False, "error": refund.get("error", "退款失败")}
        decision = payment.refund(amount, refund["refund_txn"])
        return {
            "ok": True,
            "refund_txn": refund["refund_txn"],
            "need_fiscal_reverse": decision["need_fiscal_reverse"],
        }
