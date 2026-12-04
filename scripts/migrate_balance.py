#!/usr/bin/env python3
"""会员余额迁移脚本（TC-2.2.2，21-数据迁移方案六步 SOP 落地）。

只迁一张表——会员余额。硬门禁：导入前后金额汇总必须相等（S == S'），
差一分钱都不切生产（一票否决项）。

用法：
    python3 scripts/migrate_balance.py <余额表.csv> --verify-only

CSV 列：手机号,余额（或 phone,balance，兼容中英文表头）

设计：
    - 清洗/规范化/汇总/对账逻辑是纯函数（parse_balance_rows / verify_totals），
      可在 CI 中单测，把"一票否决"变成可执行判据。
    - 真正的导入需 Odoo 环境（调用 ylb.stored.value.migrate_one），本脚本
      在 --verify-only 模式下只做预检与对账，不写库。
"""

import csv
import sys
from decimal import Decimal, InvalidOperation
from pathlib import Path

# 复用金额工具（纯模块）
_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(_ROOT / "addons" / "ylb_base" / "models"))
import money  # noqa: E402


def normalize_phone(value):
    """手机号规范化：去空格、去区号前缀差异，统一为 11 位数字串。"""
    s = str(value or "").strip().replace(" ", "").replace("-", "")
    if s.startswith("+86"):
        s = s[3:]
    if s.startswith("86") and len(s) == 13:
        s = s[2:]
    return s


def to_amount(value):
    """余额转 Decimal，非法返回 None。"""
    try:
        return money.to_decimal(str(value).strip())
    except (InvalidOperation, ValueError, AttributeError):
        return None


def parse_balance_rows(rows):
    """清洗余额表。返回 (有效记录list, 异常记录list)。

    有效记录：{"phone", "amount", "raw_balance"}
    异常：负余额、重复手机号、空手机号、非数字余额 → 进人工清单。
    """
    valid, issues = [], []
    seen = set()
    for i, row in enumerate(rows, start=2):
        raw_phone = row.get("手机号") or row.get("phone") or ""
        raw_bal = row.get("余额") or row.get("balance") or ""
        phone = normalize_phone(raw_phone)
        amount = to_amount(raw_bal)

        if len(phone) != 11 or not phone.isdigit():
            issues.append(f"第{i}行：手机号非法（{raw_phone}）")
            continue
        if amount is None:
            issues.append(f"第{i}行：余额非数字（{raw_bal}）")
            continue
        if amount < 0:
            issues.append(f"第{i}行：负余额 {amount}（手机号 {phone}）")
            continue
        if phone in seen:
            issues.append(f"第{i}行：重复手机号 {phone}（不自动累加，挂人工）")
            continue
        seen.add(phone)
        valid.append({"phone": phone, "amount": amount, "raw_balance": raw_bal})
    return valid, issues


def totals(records):
    """汇总：返回 (总金额 Decimal, 笔数)。"""
    return money.quantize(sum((r["amount"] for r in records), Decimal("0"))), len(records)


def verify_totals(source_records, target_records):
    """双向校验（硬门禁）：金额与笔数都必须相等。

    Returns:
        (bool, dict): 是否对平, 明细报告dict
    """
    s_amount, s_count = totals(source_records)
    t_amount, t_count = totals(target_records)
    return (
        s_amount == t_amount and s_count == t_count,
        {
            "source_amount": s_amount,
            "target_amount": t_amount,
            "amount_diff": money.quantize(t_amount - s_amount),
            "source_count": s_count,
            "target_count": t_count,
            "count_diff": t_count - s_count,
        },
    )


def read_csv(path):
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
    valid, issues = parse_balance_rows(rows)
    amount, count = totals(valid)
    lines = [
        "会员余额迁移预检报告（21 号方案 步骤1-3）",
        f"源文件：{path.name}",
        f"有效记录：{count} 笔，金额汇总：{amount}",
        f"异常记录：{len(issues)} 笔",
        "",
        "【异常清单（挂人工，不自动累加）】",
        *(["  " + x for x in issues] if issues else ["  无"]),
        "",
        "【导入后须重跑双向校验】S == S' 且 N == N'，差异为 0 方可切生产。",
        "导入阶段（需 Odoo 环境）：逐笔调用 ylb.stored.value.migrate_one(phone, amount, key)。",
    ]
    print("\n".join(lines))
    return 0 if not issues else 2


if __name__ == "__main__":
    sys.exit(main(sys.argv))
