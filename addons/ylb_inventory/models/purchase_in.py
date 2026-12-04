"""采购入库单（TC-2.3.2）：选商品/数量/进价 → 审核后增加库存 + 写流水。"""

from odoo import api, fields, models


class YlbPurchaseIn(models.Model):
    _name = "ylb.purchase.in"
    _description = "磐石采购入库单"

    name = fields.Char(string="单号", default="新单", readonly=True, copy=False)
    partner_id = fields.Many2one("res.partner", string="供应商")
    state = fields.Selection(
        [("draft", "草稿"), ("done", "已审核")], string="状态", default="draft"
    )
    line_ids = fields.One2many("ylb.purchase.in.line", "order_id", string="明细")
    total_qty = fields.Float(string="总数量", compute="_compute_total", store=True)
    total_amount = fields.Float(string="总金额", compute="_compute_total", store=True)

    @api.depends("line_ids.qty", "line_ids.price_unit")
    def _compute_total(self):
        for rec in self:
            rec.total_qty = sum(rec.line_ids.mapped("qty"))
            rec.total_amount = sum(
                line.qty * line.price_unit for line in rec.line_ids
            )

    @api.model_create_multi
    def create(self, vals_list):
        for vals in vals_list:
            if vals.get("name", "新单") == "新单":
                vals["name"] = self.env["ir.sequence"].next_by_code(
                    "ylb.purchase.in"
                ) or ("RK-" + fields.Datetime.now().strftime("%Y%m%d%H%M%S%f"))
        return super().create(vals_list)

    def action_confirm(self):
        """审核：逐行增加库存（复用 stock.quant），写流水。"""
        for rec in self:
            if rec.state == "done":
                continue  # 幂等：已审核不重复入库
            for line in rec.line_ids:
                self.env["stock.quant"].receive_stock(
                    line.product_id, line.qty, ref=rec.name
                )
            rec.state = "done"
        return True


class YlbPurchaseInLine(models.Model):
    _name = "ylb.purchase.in.line"
    _description = "磐石采购入库明细"

    order_id = fields.Many2one("ylb.purchase.in", string="入库单", required=True, ondelete="cascade")
    product_id = fields.Many2one("product.product", string="商品", required=True)
    qty = fields.Float(string="数量", required=True, default=1.0)
    price_unit = fields.Float(string="进价", default=0.0)
