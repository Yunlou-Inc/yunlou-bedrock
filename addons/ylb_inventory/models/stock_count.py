"""盘点单（TC-2.3.3）：录实盘数 → 生成差异 → 审核后调账 + 差异留痕。"""

from odoo import api, fields, models

from . import ledger


class YlbStockCount(models.Model):
    _name = "ylb.stock.count"
    _description = "磐石盘点单"

    name = fields.Char(string="单号", default="新单", readonly=True, copy=False)
    state = fields.Selection(
        [("draft", "草稿"), ("done", "已审核")], string="状态", default="draft"
    )
    line_ids = fields.One2many("ylb.stock.count.line", "order_id", string="明细")

    @api.model_create_multi
    def create(self, vals_list):
        for vals in vals_list:
            if vals.get("name", "新单") == "新单":
                vals["name"] = self.env["ir.sequence"].next_by_code(
                    "ylb.stock.count"
                ) or ("PD-" + fields.Datetime.now().strftime("%Y%m%d%H%M%S%f"))
        return super().create(vals_list)

    def action_load_stock(self):
        """按当前账面库存生成待盘点明细（实盘数默认填账面数，等人工改）。"""
        for rec in self:
            lines = []
            for line in rec.line_ids:
                quant = self.env["stock.quant"].sudo().search(
                    [("product_id", "=", line.product_id.id)], limit=1
                )
                book = quant.quantity if quant else 0.0
                line.book_qty = book
                if not line.actual_qty:
                    line.actual_qty = book
            return True

    def action_confirm(self):
        """审核：按差异调账（账存→实盘），差额写流水留痕。"""
        for rec in self:
            if rec.state == "done":
                continue
            for line in rec.line_ids:
                quant = self.env["stock.quant"].sudo().search(
                    [("product_id", "=", line.product_id.id)], limit=1
                )
                if not quant:
                    continue
                new_on_hand, txn = ledger.adjust(
                    quant.quantity, line.actual_qty, ref=rec.name
                )
                quant.sudo().write({"quantity": new_on_hand})
                if txn:
                    self.env["stock.quant"]._write_txn(
                        line.product_id, quant.location_id, txn
                    )
            rec.state = "done"
        return True


class YlbStockCountLine(models.Model):
    _name = "ylb.stock.count.line"
    _description = "磐石盘点明细"

    order_id = fields.Many2one("ylb.stock.count", string="盘点单", required=True, ondelete="cascade")
    product_id = fields.Many2one("product.product", string="商品", required=True)
    book_qty = fields.Float(string="账存数", readonly=True)
    actual_qty = fields.Float(string="实盘数", default=0.0)
    diff_qty = fields.Float(string="差异", compute="_compute_diff", store=True)

    @api.depends("book_qty", "actual_qty")
    def _compute_diff(self):
        for line in self:
            line.diff_qty = line.actual_qty - line.book_qty
