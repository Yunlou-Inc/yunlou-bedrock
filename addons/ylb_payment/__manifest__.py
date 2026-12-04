{
    "name": "云楼·磐石 - 聚合支付",
    "summary": "持牌网关对接、支付回调、超时查单、退款、对账（不碰资金池）",
    "version": "17.0.1.0.0",
    "license": "LGPL-3",
    "author": "云楼（中国）",
    "category": "Yunlou Bedrock",
    "depends": ["ylb_base", "ylb_pos_ext"],
    "data": [
        "security/ir.model.access.csv",
        "views/payment_views.xml",
    ],
    "installable": True,
    "application": False,
}
