"""库存流水：每次库存变动留痕，是库存对账的数据源（TC-2.3.6）。

账面 stock.quant 应等于 初始 + Σqty，差异必须为 0。
"""

from odoo import fields, models


class YlbStockTxn(models.Model):
    _name = "ylb.stock.txn"
    _description = "磐石库存流水"
    _order = "id desc"

    product_id = fields.Many2one("product.product", string="商品", required=True, index=True)
    location_id = fields.Many2one("stock.location", string="库位", required=True)
    type = fields.Selection(
        [
            ("receive", "采购入库"),
            ("deduct", "销售扣减"),
            ("adjust", "盘点调账"),
            ("reserve", "锁定"),
            ("release", "释放锁"),
        ],
        string="类型",
        required=True,
    )
    qty = fields.Float(string="在库变动量", help="带符号：入库/调账为正，扣减为负；锁定/释放为 0")
    locked_delta = fields.Float(string="锁定变动量", default=0.0, help="锁+，释放-")
    on_hand_after = fields.Float(string="变动后在库")
    idempotency_key = fields.Char(string="幂等键", index=True, copy=False)
    ref = fields.Char(string="关联单号")
    create_date = fields.Datetime(string="时间", readonly=True)

    _sql_constraints = [
        (
            "uniq_stock_txn_idem",
            "unique(idempotency_key)",
            "幂等键重复：该库存变动已记录",
        ),
    ]
