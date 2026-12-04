"""POS 订单扩展。

在 Odoo 原生 pos.order 上加：
    - channel：渠道（pos/online），商城预留（见 11-数据模型.md 5.3）
    - idempotency_key：幂等键，防重复提交（见 10-模块与接口规划.md 接口设计原则 2）
    - ylb_order_no：磐石订单号（序列号，P1 先简单生成，P2 接 ylb_base sequence）

不改动原生金额字段语义；金额计算边界统一走 ylb_base.models.money。
"""

from odoo import api, fields, models


class PosOrder(models.Model):
    _inherit = "pos.order"

    channel = fields.Selection(
        [("pos", "线下 POS"), ("online", "线上商城")],
        string="渠道",
        default="pos",
        index=True,
    )
    idempotency_key = fields.Char(string="幂等键", index=True, copy=False)
    ylb_order_no = fields.Char(string="磐石订单号", readonly=True, copy=False)

    # ---- 商城预留字段（11 号 5.3/5.6，P2 建表一次到位，红线缺一不可）----
    fulfillment = fields.Selection(
        [("instant", "即时"), ("pickup", "自提"), ("delivery", "配送")],
        string="履约方式",
        default="instant",
        help="一期只用自提；配送费按距离+重量为二期（11 号 5.5）",
    )
    fulfillment_status = fields.Selection(
        [
            ("pending", "待核销"),
            ("verified", "已核销"),
            ("done", "已完成"),
            ("refunded", "已退款"),
        ],
        string="履约状态",
        default="done",
    )
    pickup_code = fields.Char(
        string="自提核销码", index=True, copy=False,
        help="线上下单生成，POS 核销，一码一核（20 号 WM-5）",
    )

    _sql_constraints = [
        (
            "uniq_idempotency_key",
            "unique(idempotency_key)",
            "幂等键重复：该订单已提交，禁止重复下单",
        ),
    ]

    @api.model_create_multi
    def create(self, vals_list):
        """创建订单时自动生成磐石订单号。

        订单号在 P1 用时间戳+自增序列，P2 可平滑替换为 ylb_base sequence，
        接口不变（见 12-工程规范 不提前优化）。
        """
        for vals in vals_list:
            if not vals.get("ylb_order_no"):
                vals["ylb_order_no"] = self.env["ir.sequence"].next_by_code(
                    "ylb.pos.order"
                ) or self._fallback_order_no()
        return super().create(vals_list)

    def _fallback_order_no(self):
        """序列号未配置时的兜底订单号（保证 P1 能跑通）。"""
        from datetime import datetime

        return "YLB-" + datetime.now().strftime("%Y%m%d%H%M%S%f")
