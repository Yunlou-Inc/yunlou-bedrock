{
    "name": "云楼·磐石 - POS 扩展",
    "summary": "支付方式、小票、会员识别、订单扩展（P1 最小闭环）",
    "version": "17.0.1.0.0",
    "license": "LGPL-3",
    "author": "云楼（中国）",
    "category": "Yunlou Bedrock",
    "depends": ["point_of_sale", "ylb_base"],
    "data": [
        "security/ir.model.access.csv",
        "views/pos_order_views.xml",
        "views/receipt_report.xml",
    ],
    "assets": {
        "point_of_sale.assets": {
            "ylb_pos_ext/static/src/**/*": {},
        },
    },
    "installable": True,
    "application": False,
}
