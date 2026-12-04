"""内部接口骨架（10-模块与接口规划.md 第 3.1 节）。

P1 先落地健康检查 + 最小订单提交闭环（幂等）。
商品查询/会员/余额/库存/促销接口在 P2 由各模块实现，路径契约保持不变：
    GET  /ylb/api/product/barcode/{code}
    GET  /ylb/api/member/{phone}
    POST /ylb/api/member/deduct
    POST /ylb/api/stock/deduct
    POST /ylb/api/promo/calc
    POST /ylb/api/order/submit

原则（见 10 号）：服务端权威、幂等、可追溯、失败可见。
"""

from odoo import http
from odoo.http import request


class YlbApiController(http.Controller):

    @http.route("/ylb/api/health", type="http", auth="public", methods=["GET"], csrf=False)
    def health(self, **kw):
        """健康检查端点，供运维与联调确认服务存活（见 26 号监控）。"""
        return "OK"

    @http.route("/ylb/api/order/submit", type="json", auth="user", methods=["POST"])
    def order_submit(self, idempotency_key, session_id, lines, **kw):
        """提交订单（幂等）。

        同一 idempotency_key 重复提交返回已有订单号，不重复建单、不重复扣库存。
        数据库唯一约束（uniq_idempotency_key）是最后一道防线。

        Args:
            idempotency_key: 客户端生成的唯一键（如 UUID）。
            session_id: POS 会话 ID。
            lines: 行列表 [{"product_id": int, "qty": float, "price_unit": float}, ...]。

        Returns:
            dict: {"order_no": str, "id": int, "reused": bool}
        """
        if not idempotency_key:
            return {"error": "缺少幂等键", "reused": False}

        # 幂等查重：已提交直接返回原单
        existing = request.env["pos.order"].sudo().search(
            [("idempotency_key", "=", idempotency_key)], limit=1
        )
        if existing:
            return {
                "order_no": existing.ylb_order_no or existing.name,
                "id": existing.id,
                "reused": True,
            }

        # 服务端权威：金额由 Odoo 按行重算，不接受客户端传入的总价
        order_vals = {
            "session_id": session_id,
            "idempotency_key": idempotency_key,
            "lines": [
                (0, 0, {
                    "product_id": ln["product_id"],
                    "qty": ln["qty"],
                    "price_unit": ln["price_unit"],
                })
                for ln in lines
            ],
        }
        order = request.env["pos.order"].sudo().create(order_vals)
        return {
            "order_no": order.ylb_order_no or order.name,
            "id": order.id,
            "reused": False,
        }
