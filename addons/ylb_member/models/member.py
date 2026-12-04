"""会员主数据。

按手机号统一线上线下身份（11 号 5.4）：phone 为匹配主键，
openid 为关联字段、不作为主键。
"""

from odoo import api, fields, models


class YlbMember(models.Model):
    _name = "ylb.member"
    _description = "磐石会员"
    _order = "id desc"

    name = fields.Char(string="姓名", required=True)
    phone = fields.Char(string="手机号", required=True, index=True)
    openid = fields.Char(string="微信 openid", help="关联字段，不作为主键（11 号 5.4）")
    points = fields.Float(string="积分", default=0.0, help="一期不迁积分，可公告清零")

    stored_value_id = fields.One2many(
        "ylb.stored.value", "member_id", string="储值账户"
    )
    txn_ids = fields.One2many("ylb.member.txn", "member_id", string="余额流水")

    _sql_constraints = [
        ("uniq_member_phone", "unique(phone)", "手机号已存在，会员重复"),
    ]

    def balance(self):
        """取当前储值余额（无账户返回 0）。"""
        self.ensure_one()
        acct = self.env["ylb.stored.value"].search(
            [("member_id", "=", self.id)], limit=1
        )
        return acct.balance if acct else 0.0

    @api.model
    def find_or_create_by_phone(self, phone, name=None):
        """按手机号找会员，无则新建（迁移与识别共用，防重复建档）。"""
        rec = self.sudo().search([("phone", "=", phone)], limit=1)
        if rec:
            return rec
        return self.sudo().create({"phone": phone, "name": name or phone})
