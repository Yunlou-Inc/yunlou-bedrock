#!/usr/bin/env python3
"""商品批量导入脚本（TC-2.1.2）。

不迁思迅历史商品，重建商品档案。读取 Excel/CSV，校验后导入。

用法：
    python3 scripts/import_products.py <csv文件> [--report <报告路径>]

模板列（表头）：品名,条码,规格,单位,进价,售价,税率,类目
校验：
    - 必填：品名、条码、售价
    - 条码合法性（barcode_utils.validate）+ 重复条码拦截
    - 金额用 Decimal，禁止 float 误差

说明：本脚本的解析/校验逻辑（parse_row / validate_rows）不依赖 Odoo，
可在 CI 中纯逻辑单测；导入部分需 Odoo 环境，由 odoo 连接执行。
"""

import csv
import sys
from decimal import Decimal, InvalidOperation
from pathlib import Path

# 允许从仓库任意位置运行时都能找到 ylb_product 的条码工具
_ADDONS = Path(__file__).resolve().parents[1] / "addons" / "ylb_product" / "models"
sys.path.insert(0, str(_ADDONS))
import barcode_utils  # noqa: E402

REQUIRED = ["品名", "条码", "售价"]
ALL_COLUMNS = REQUIRED + ["规格", "单位", "进价", "税率", "类目"]


def to_decimal(value, default=Decimal("0")):
    """安全转 Decimal，失败返回 default。"""
    try:
        return Decimal(str(value).strip())
    except (InvalidOperation, ValueError, AttributeError):
        return default


def parse_row(row, line_no):
    """解析并校验单行。返回 (数据dict 或 None, 错误列表)。"""
    errors = []
    data = {k: (row.get(k) or "").strip() for k in ALL_COLUMNS}

    for key in REQUIRED:
        if not data.get(key):
            errors.append(f"第{line_no}行：必填字段「{key}」为空")

    ok, normalized, err = barcode_utils.validate(data.get("条码", ""))
    if not ok:
        errors.append(f"第{line_no}行：条码非法（{err}）")
    else:
        data["条码"] = normalized

    price = to_decimal(data.get("售价", "0"))
    if price <= 0:
        errors.append(f"第{line_no}行：售价必须大于 0")
    data["售价"] = price
    data["进价"] = to_decimal(data.get("进价", "0"))
    data["税率"] = to_decimal(data.get("税率", "0"))

    if errors:
        return None, errors
    return data, []


def validate_rows(rows):
    """批量校验，返回 (有效数据列表, 错误列表, 重复条码列表)。"""
    valid, errors, duplicates = [], [], []
    seen = set()
    for i, row in enumerate(rows, start=2):  # 第1行是表头
        data, errs = parse_row(row, i)
        if errs:
            errors.extend(errs)
            continue
        code = data["条码"]
        if code in seen:
            duplicates.append(f"第{i}行：重复条码 {code}")
            continue
        seen.add(code)
        valid.append(data)
    return valid, errors, duplicates


def read_csv(path):
    """读 CSV（utf-8-sig 兼容 Excel 导出的 BOM）。"""
    with open(path, encoding="utf-8-sig", newline="") as f:
        return list(csv.DictReader(f))


def main(argv):
    if len(argv) < 2:
        print(__doc__)
        return 1
    path = Path(argv[1])
    if not path.exists():
        print(f"文件不存在：{path}")
        return 1

    rows = read_csv(path)
    valid, errors, duplicates = validate_rows(rows)
    report = [
        f"商品导入预检报告：{path.name}",
        f"总行数：{len(rows)}，有效：{len(valid)}，错误：{len(errors)}，重复条码：{len(duplicates)}",
        "",
        "【错误行】" + ("\n" + "\n".join(errors) if errors else " 无"),
        "",
        "【重复条码】" + ("\n" + "\n".join(duplicates) if duplicates else " 无"),
    ]
    print("\n".join(report))

    if "--report" in argv:
        idx = argv.index("--report")
        if idx + 1 < len(argv):
            Path(argv[idx + 1]).write_text("\n".join(report), encoding="utf-8")

    # 有错误或重复则不进入导入阶段（宁可停，不带病入库）
    return 0 if not errors and not duplicates else 2


if __name__ == "__main__":
    sys.exit(main(sys.argv))
