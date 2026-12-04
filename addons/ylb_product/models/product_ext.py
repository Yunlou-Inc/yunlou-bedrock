"""商品模板扩展。

在 Odoo 原生 product.template 上加：
    - 会员价（基础促销用，见 14-P2施工卡 TC-2.4.4）
    - 商城预留字段（见 11-数据模型.md 第五节，红线：P2 建表一次到位）

落地决策（自我校验）：11 号画的 PRODUCT 是逻辑模型；因 TC-2.3.1 要求复用
stock.quant（它关联原生 product.product），故商品主数据继承原生产品，
不另起炉灶。字段语义与图纸一致。
"""

from odoo import fields, models


class ProductTemplate(models.Model):
    _inherit = "product.template"

    # ---- 商超业务字段 ----
    member_price = fields.Float(
        string="会员价",
        default=0.0,
        help="会员专属价；0 表示不设会员价，收银时回落售价",
    )
    sale_unit = fields.Char(string="销售单位", default="件", help="如：件/袋/瓶/kg")

    # ---- 商城预留字段（11 号 5.1，一期只建字段不启用业务）----
    online_saleable = fields.Boolean(
        string="线上可售", default=False, help="标品 True；生鲜/称重 False"
    )
    sku_specs = fields.Text(string="规格 SKU", help="JSON：线上规格")
    online_price = fields.Float(string="线上展示价", help="一期 = 线下售价（同价机制 WM-3）")
    online_images = fields.Text(string="线上图文", help="JSON：图片地址列表")
    online_status = fields.Selection(
        [("draft", "草稿"), ("on", "上架"), ("off", "下架")],
        string="线上状态",
        default="draft",
    )

    # 一条码表的反向关联（供商品表单内嵌管理）
    ylb_barcode_ids = fields.One2many(
        "ylb.product.barcode", "product_tmpl_id", string="条码列表"
    )
