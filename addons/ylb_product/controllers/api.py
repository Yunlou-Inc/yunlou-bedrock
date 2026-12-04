"""商品查询接口（10-模块与接口规划 3.1）。

路径统一加 /ylb 前缀，避免与 Odoo 原生 /api 路由冲突（落地决策，已在 P1 约定）。

    GET /ylb/api/product/barcode/{code} → 名称/价格/库存

服务端权威：价格取商品档案、库存取 stock.quant（唯一真相），
不接受客户端传入价格（见 10 号接口设计原则 1）。
"""

from odoo import http
from odoo.http import request

from odoo.addons.ylb_product.models.barcode_utils import validate


class YlbProductApi(http.Controller):

    @http.route(
        "/ylb/api/product/barcode/<string:code>",
        type="json",
        auth="user",
        methods=["GET"],
    )
    def product_by_barcode(self, code, **kw):
        """按条码查商品，返回服务端权威的价格与库存。

        Returns:
            dict: 命中 {found: true, product_id, name, price, qty}
                  未命中 {found: false, error: 原因}
        """
        ok, normalized, err = validate(code)
        if not ok:
            return {"found": False, "error": err}

        barcode_rec = request.env["ylb.product.barcode"].sudo().search(
            [("barcode", "=", normalized), ("active", "=", True)], limit=1
        )
        if not barcode_rec:
            return {"found": False, "error": f"条码 {normalized} 未匹配到商品"}

        product = barcode_rec.product_tmpl_id
        # 库存取 stock.quant 汇总（服务端权威，唯一真相）
        qty = sum(product.product_variant_ids.mapped("qty_available"))
        return {
            "found": True,
            "product_id": product.id,
            "name": product.name,
            "price": product.list_price,
            "qty": qty,
            "barcode": normalized,
        }
