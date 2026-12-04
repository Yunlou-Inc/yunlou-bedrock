"""日结营业额汇总（TC-1.4.3）。

按当日、按渠道汇总已完成订单的应付金额，供日结对账使用。
金额以 Decimal 计算，返回时转 float 供 Odoo 报表字段使用；
对账脚本（22 号方案）另取原始明细逐笔核对，不依赖这里的汇总数。
"""

from odoo import fields, models

from odoo.addons.ylb_base.models.money import ZERO, from_odoo


class PosDayReport(models.TransientModel):
    _name = "ylb.pos.day.report"
    _description = "POS 日结营业额（向导）"

    date = fields.Date(string="日期", default=fields.Date.context_today, required=True)
    total_amount = fields.Float(string="营业额", readonly=True)
    order_count = fields.Integer(string="订单数", readonly=True)
    pos_amount = fields.Float(string="线下营业额", readonly=True)
    online_amount = fields.Float(string="线上营业额", readonly=True)

    def action_compute(self):
        """计算指定日期的日结汇总。"""
        for rec in self:
            orders = self.env["pos.order"].search([
                ("date_order", ">=", f"{rec.date} 00:00:00"),
                ("date_order", "<=", f"{rec.date} 23:59:59"),
                ("state", "in", ["paid", "done", "invoiced"]),
            ])
            total = ZERO
            pos_total = ZERO
            online_total = ZERO
            for order in orders:
                amount = from_odoo(order.amount_total)
                total += amount
                if order.channel == "online":
                    online_total += amount
                else:
                    pos_total += amount
            rec.update({
                "total_amount": float(total),
                "pos_amount": float(pos_total),
                "online_amount": float(online_total),
                "order_count": len(orders),
            })
        return True
