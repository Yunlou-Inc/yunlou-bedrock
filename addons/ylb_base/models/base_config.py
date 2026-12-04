"""云楼·磐石 基础配置。

单例配置项：安全库存阈值、订单号前缀等全局参数。
不污染 Odoo 原生 ir.config_parameter，集中在此便于审计与界面维护。
"""

from odoo import fields, models


class YlbConfig(models.Model):
    _name = "ylb.config"
    _description = "云楼·磐石 基础配置（单例）"

    name = fields.Char(string="名称", default="云楼·磐石配置", readonly=True)

    # 离线降级：低于此安全阈值的商品在离线时禁售（见 09-系统架构 4.3）
    safety_stock_threshold = fields.Integer(
        string="离线安全库存阈值",
        default=3,
        help="离线时可用库存低于该值的商品置灰禁售",
    )

    # 订单号前缀，序列号由 ylb_base 的 sequence 提供
    order_prefix = fields.Char(string="订单号前缀", default="YLB")

    # 储值线上通用降级开关（见 23-储值资金合规方案 第六节）
    stored_value_online_enabled = fields.Boolean(
        string="储值线上通用开关",
        default=False,
        help="财务未确认资金方案或账不平时保持关闭；开启前须书面确认",
    )

    def _get_config(self):
        """取单例配置，不存在则创建。"""
        config = self.search([], limit=1)
        if not config:
            config = self.create({})
        return config
