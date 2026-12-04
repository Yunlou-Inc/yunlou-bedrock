"""会员识别与余额抵扣接口（10 号 3.1、TC-2.2.4）。

    GET  /ylb/api/member/{phone}   → 会员 + 余额
    POST /ylb/api/member/deduct    → 幂等抵扣

服务端权威：余额服务端算，不接受客户端传余额（10 号原则 1）。
"""

from odoo import http
from odoo.http import request


class YlbMemberApi(http.Controller):

    @http.route("/ylb/api/member/<string:phone>", type="json", auth="user", methods=["GET"])
    def member_by_phone(self, phone, **kw):
        member = request.env["ylb.member"].sudo().search(
            [("phone", "=", phone)], limit=1
        )
        if not member:
            return {"found": False, "error": "未找到该手机号对应的会员"}
        return {
            "found": True,
            "member_id": member.id,
            "name": member.name,
            "phone": member.phone,
            "balance": member.balance(),
        }

    @http.route("/ylb/api/member/deduct", type="json", auth="user", methods=["POST"])
    def member_deduct(self, phone, amount, idempotency_key, channel="pos", ref="", **kw):
        """幂等抵扣：同一 idempotency_key 重复调用只扣一次。"""
        if not idempotency_key:
            return {"ok": False, "error": "缺少幂等键"}
        member = request.env["ylb.member"].sudo().search(
            [("phone", "=", phone)], limit=1
        )
        if not member:
            return {"ok": False, "error": "未找到会员"}
        acct = request.env["ylb.stored.value"].sudo().search(
            [("member_id", "=", member.id)], limit=1
        )
        if not acct:
            return {"ok": False, "error": "会员无储值账户"}
        try:
            new_balance, reused = acct.deduct_amount(
                amount, idempotency_key, channel, ref
            )
        except ValueError as e:
            return {"ok": False, "error": str(e)}
        return {"ok": True, "balance": new_balance, "reused": reused}
