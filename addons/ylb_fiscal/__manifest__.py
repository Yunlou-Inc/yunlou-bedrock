{
    "name": "云楼·磐石 - 税控发票",
    "summary": "开票、红冲、财务凭证串联（不自研税控底层）",
    "version": "17.0.1.0.0",
    "license": "LGPL-3",
    "author": "云楼（中国）",
    "category": "Yunlou Bedrock",
    "depends": ["ylb_base", "ylb_pos_ext", "ylb_payment"],
    "data": [
        "security/ir.model.access.csv",
        "views/fiscal_views.xml",
    ],
    "installable": True,
    "application": False,
}
