"""余额流水：所有余额变动的留痕表（不可篡改、可审计）。

幂等最后防线：idempotency_key 数据库唯一约束。
"""

from odoo import fields, models


class YlbMemberTxn(models.Model):
    _name = "ylb.member.txn"
    _description = "磐石会员余额流水"
    _order = "id desc"

    member_id = fields.Many2one("ylb.member", string="会员", required=True, index=True)
    type = fields.Selection(
        [
            ("migrate", "迁移导入"),
            ("recharge", "充值"),
            ("consume", "消费抵扣"),
            ("refund_reverse", "退款回冲"),
        ],
        string="类型",
        required=True,
    )
    amount = fields.Float(string="变动额", required=True, help="带符号：充值/回冲为正，消费为负")
    balance_after = fields.Float(string="变动后余额", required=True)
    idempotency_key = fields.Char(string="幂等键", index=True, copy=False)
    channel = fields.Selection(
        [("pos", "线下 POS"), ("online", "线上商城")], string="渠道", default="pos"
    )
    ref = fields.Char(string="关联单号/原流水", help="退款回冲指向原消费幂等键")
    create_date = fields.Datetime(string="时间", readonly=True)

    _sql_constraints = [
        (
            "uniq_txn_idempotency",
            "unique(idempotency_key)",
            "幂等键重复：该余额变动已记录，禁止重复入账",
        ),
    ]
