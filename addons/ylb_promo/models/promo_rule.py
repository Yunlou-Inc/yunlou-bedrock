"""促销规则模型（TC-2.4.1）：满减/折扣/会员价 + 优先级/叠加策略字段。

会员价挂在商品上（ylb_product），本模型管满减和折扣两类规则。
"""

from odoo import fields, models


class YlbPromoRule(models.Model):
    _name = "ylb.promo.rule"
    _description = "磐石促销规则"

    name = fields.Char(string="规则名称", required=True)
    type = fields.Selection(
        [("full_reduction", "满减"), ("discount", "折扣")],
        string="类型",
        required=True,
    )
    threshold = fields.Float(string="满减门槛", help="满 X 元；仅满减用")
    reduce_amount = fields.Float(string="减免金额", help="减 Y 元；仅满减用")
    discount_rate = fields.Float(string="折扣率", help="0-1，如 0.9 表示 9 折；仅折扣用")
    priority = fields.Integer(string="优先级", default=10, help="数字越小越先应用")
    active = fields.Boolean(string="启用", default=True)
    date_from = fields.Datetime(string="开始时间")
    date_to = fields.Datetime(string="结束时间")
