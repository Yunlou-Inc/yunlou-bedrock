"""权威库存扣减接口（10 号 3.1、TC-2.3.4）。

    POST /ylb/api/stock/deduct → 服务端权威，幂等 + 事务锁，防超卖。

POS 不直接改库存，一律走此接口（10 号接口设计原则 1）。
"""

from odoo import http
from odoo.http import request


class YlbInventoryApi(http.Controller):

    @http.route("/ylb/api/stock/deduct", type="json", auth="user", methods=["POST"])
    def stock_deduct(self, product_id, qty, idempotency_key, ref="", **kw):
        if not idempotency_key:
            return {"ok": False, "error": "缺少幂等键"}
        product = request.env["product.product"].sudo().browse(product_id)
        if not product.exists():
            return {"ok": False, "error": "商品不存在"}
        try:
            new_qty, reused = request.env["stock.quant"].sudo().deduct_stock(
                product, qty, idempotency_key, ref=ref
            )
        except ValueError as e:
            # 失败可见：超卖/库存不足明确反馈，不让 POS 静默继续（10 号原则 4）
            return {"ok": False, "error": str(e)}
        return {"ok": True, "qty_after": new_qty, "reused": reused}
