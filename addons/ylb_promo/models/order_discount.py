"""按行优惠明细表（11 号 2.2 的落地）。

每笔优惠记录：规则ID / 分摊到哪行 / 金额 / 时间 / 关联订单。
退单时按行回退，可追溯——这是第三个硬停止点的核心表。
"""

from odoo import fields, models


class YlbOrderDiscount(models.Model):
    _name = "ylb.order.discount"
    _description = "磐石订单优惠分摊明细"
    _order = "order_id, line_index"

    order_id = fields.Many2one("pos.order", string="订单", required=True, index=True)
    line_index = fields.Integer(string="行序号", required=True, help="订单行索引，从 0 起")
    rule_type = fields.Selection(
        [
            ("member_price", "会员价"),
            ("full_reduction", "满减"),
            ("discount", "折扣"),
        ],
        string="规则类型",
        required=True,
    )
    rule_id = fields.Char(string="规则标识", help="规则ID或规则类型标识")
    amount = fields.Float(string="优惠金额", required=True)
    create_date = fields.Datetime(string="时间", readonly=True)
