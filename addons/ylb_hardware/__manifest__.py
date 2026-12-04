{
    "name": "云楼·磐石 - 硬件桥接",
    "summary": "对接本地硬件桥接服务（小票/钱箱/扫码/PLU）",
    "version": "17.0.1.0.0",
    "license": "LGPL-3",
    "author": "云楼（中国）",
    "category": "Yunlou Bedrock",
    "depends": ["ylb_base", "ylb_pos_ext"],
    "data": [
        "security/ir.model.access.csv",
        "views/hardware_views.xml",
    ],
    "installable": True,
    "application": False,
}
