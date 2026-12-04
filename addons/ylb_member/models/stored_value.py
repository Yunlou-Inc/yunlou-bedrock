"""储值账户：余额迁移落点 + 幂等抵扣的持久化层。

业务逻辑调用纯逻辑账本 ledger.py，本层只负责：
    - 从数据库读流水、重建账本
    - 在同一事务写回 balance 与新增流水
    - 用数据库唯一约束兜住幂等（防并发重复扣）

迁移字段：source / migrated_at（11 号 2.1）。
线上通用降级开关由 ylb.config.stored_value_online_enabled 控制（23 号第六节）。
"""

from odoo import api, fields, models

from . import ledger


class YlbStoredValue(models.Model):
    _name = "ylb.stored.value"
    _description = "磐石会员储值账户"
    _order = "member_id"

    member_id = fields.Many2one("ylb.member", string="会员", required=True, index=True)
    phone = fields.Char(string="手机号（迁移匹配键）", related="member_id.phone", store=True)
    balance = fields.Float(string="余额", default=0.0)
    source = fields.Selection(
        [("migrated", "迁移导入"), ("recharge", "充值"), ("consume", "消费")],
        string="余额来源",
        default="recharge",
    )
    migrated_at = fields.Datetime(string="迁移时间", readonly=True)

    _sql_constraints = [
        ("uniq_stored_member", "unique(member_id)", "一个会员只能有一个储值账户"),
    ]

    def _load_ledger(self):
        """从流水重建账本状态（余额 + 流水列表），供纯逻辑计算。"""
        self.ensure_one()
        txns = self.env["ylb.member.txn"].sudo().search(
            [("member_id", "=", self.member_id.id)], order="id asc"
        )
        raw = [
            {
                "type": t.type,
                "amount": t.amount,
                "balance_after": t.balance_after,
                "idempotency_key": t.idempotency_key,
                "channel": t.channel,
                "ref": t.ref,
            }
            for t in txns
        ]
        return self.balance, raw

    def _write_txn(self, txn):
        """持久化一笔流水。幂等键唯一约束冲突时由调用方捕获。"""
        self.env["ylb.member.txn"].sudo().create(
            {
                "member_id": self.member_id.id,
                "type": txn["type"],
                "amount": txn["amount"],
                "balance_after": txn["balance_after"],
                "idempotency_key": txn["idempotency_key"],
                "channel": txn.get("channel", "pos"),
                "ref": txn.get("ref", ""),
            }
        )

    def deduct_amount(self, amount, idempotency_key, channel="pos", ref=""):
        """幂等抵扣：返回 (新余额, 是否复用)。"""
        self.ensure_one()
        balance, txns = self._load_ledger()
        new_balance, new_txns, reused = ledger.deduct(
            balance, txns, amount, idempotency_key, channel, ref
        )
        if reused:
            return self.balance, True
        self._write_txn(new_txns[-1])
        self.write({"balance": new_balance, "source": "consume"})
        return new_balance, False

    def recharge_amount(self, amount, idempotency_key, channel="pos", ref=""):
        """幂等充值：返回 (新余额, 是否复用)。"""
        self.ensure_one()
        balance, txns = self._load_ledger()
        new_balance, new_txns, reused = ledger.recharge(
            balance, txns, amount, idempotency_key, channel, ref
        )
        if reused:
            return self.balance, True
        self._write_txn(new_txns[-1])
        self.write({"balance": new_balance, "source": "recharge"})
        return new_balance, False

    def verify_balance(self):
        """对账：账本 balance 是否等于流水重算值（21/22 号硬门禁）。"""
        self.ensure_one()
        balance, txns = self._load_ledger()
        recomputed = ledger.balance_from_txns(0, txns)
        return abs(recomputed - ledger.money.to_decimal(balance)) < ledger.money.CENT

    @api.model
    def migrate_one(self, phone, amount, migrate_key):
        """迁移单笔余额（幂等）：建/找会员 → 建账户 → 写 migrate 流水。"""
        member = self.env["ylb.member"].find_or_create_by_phone(phone, phone)
        acct = self.search([("member_id", "=", member.id)], limit=1)
        if not acct:
            acct = self.create(
                {"member_id": member.id, "source": "migrated"}
            )
        balance, txns = acct._load_ledger()
        # 迁移幂等：同一键已入账则跳过（apply_changes 只返回二元组，不判重）
        if any(t.get("idempotency_key") == migrate_key for t in txns):
            return acct, False
        new_balance, new_txns = ledger.apply_changes(
            balance,
            txns,
            {
                "type": "migrate",
                "amount": amount,
                "idempotency_key": migrate_key,
                "channel": "pos",
                "ref": "思迅迁移",
            },
        )
        acct._write_txn(new_txns[-1])
        acct.write({"balance": new_balance, "source": "migrated"})
        from odoo import fields as _fields

        acct.write({"migrated_at": _fields.Datetime.now()})
        return acct, True
