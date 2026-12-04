"""多条码模型。

一个商品支持多个条码（自带 EAN 码 + 店内码 + 称重标签码），
条码全局唯一——这是 POS 扫码精确定位商品的前提（TC-2.1.3）。

不改写原生 product.barcode，独立建表，避免与 Odoo 多渠道条码模块耦合。
"""

from odoo import api, fields, models

from .barcode_utils import normalize, validate


class YlbProductBarcode(models.Model):
    _name = "ylb.product.barcode"
    _description = "磐石商品条码（一商品多码）"
    _order = "id"

    product_tmpl_id = fields.Many2one(
        "product.template", string="商品", required=True, ondelete="cascade", index=True
    )
    barcode = fields.Char(string="条码", required=True, index=True)
    code_type = fields.Selection(
        [("ean", "商品自带码"), ("internal", "店内码"), ("weight", "称重标签码")],
        string="码类型",
        default="internal",
    )
    active = fields.Boolean(string="启用", default=True)

    _sql_constraints = [
        (
            "uniq_barcode",
            "unique(barcode)",
            "条码已存在，禁止重复（一个条码只能对应一个商品）",
        ),
    ]

    @api.model_create_multi
    def create(self, vals_list):
        """写入前统一规范化条码，保证查重口径一致。"""
        for vals in vals_list:
            if vals.get("barcode"):
                vals["barcode"] = normalize(vals["barcode"])
        return super().create(vals_list)

    def write(self, vals):
        if vals.get("barcode"):
            vals["barcode"] = normalize(vals["barcode"])
        return super().write(vals)

    @api.model
    def find_product(self, code):
        """按条码精确查找商品模板。

        Returns:
            product.template 记录集（可能为空），调用方判断是否找到。
        """
        ok, normalized, _err = validate(code)
        if not ok:
            return self.env["product.template"]
        rec = self.sudo().search(
            [("barcode", "=", normalized), ("active", "=", True)], limit=1
        )
        return rec.product_tmpl_id
