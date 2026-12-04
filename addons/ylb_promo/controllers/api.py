"""促销计算接口（10 号 3.1、TC-2.4.5）。

    POST /ylb/api/promo/calc → 服务端统一计算，返回可追溯优惠明细。

服务端权威：促销规则、会员价都在服务端，POS 只传购物车商品和会员标识，
不接受客户端自报优惠金额（10 号原则 1）。
"""

from odoo import http
from odoo.http import request

from odoo.addons.ylb_promo.models import engine


class YlbPromoApi(http.Controller):

    @http.route("/ylb/api/promo/calc", type="json", auth="user", methods=["POST"])
    def promo_calc(self, lines, phone=None, **kw):
        """计算购物车优惠，返回按行明细。

        Args:
            lines: [{product_id, qty, price_unit}, ...]（price_unit 由服务端商品档案带入更稳妥，
                    这里接收但后续可改为只传 product_id+qty 由服务端取价）
            phone: 会员手机号（识别会员价），可不传。
        """
        # 会员价：从会员购买记录取商品会员价（简化：按 product.member_price）
        member_prices = {}
        if phone:
            member = request.env["ylb.member"].sudo().search(
                [("phone", "=", phone)], limit=1
            )
            if member:
                for ln in lines:
                    product = request.env["product.product"].sudo().browse(
                        ln["product_id"]
                    )
                    if product.exists() and product.member_price > 0:
                        member_prices[ln["product_id"]] = product.member_price

        # 启用的满减/折扣规则（取优先级最高的一条满减、一条折扣，一期简化）
        rules = request.env["ylb.promo.rule"].sudo().search(
            [("active", "=", True)], order="priority asc"
        )
        full_reduction = None
        discount_rate = None
        for rule in rules:
            if rule.type == "full_reduction" and full_reduction is None:
                full_reduction = {
                    "threshold": rule.threshold,
                    "reduce": rule.reduce_amount,
                }
            elif rule.type == "discount" and discount_rate is None:
                discount_rate = rule.discount_rate

        result = engine.calculate(
            lines,
            member_prices=member_prices,
            full_reduction=full_reduction,
            discount_rate=discount_rate,
        )
        ok, detail = engine.verify_conservation(result)
        return {
            "ok": ok,
            "lines": result["lines"],
            "discounts": result["discounts"],
            "line_subtotal": result["line_subtotal"],
            "total_discount": result["total_discount"],
            "payable": result["payable"],
            "conservation": detail,
        }
