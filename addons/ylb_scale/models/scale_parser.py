"""生鲜标签秤条码解析纯逻辑（P6 WP-6.1，依据 18-P6施工卡 + 07-硬件适配方案）。

复用 bridge/scanner.py 的 parse_weight_barcode 骨架，P6 补齐四件事：
    1. 校验位算法（EAN-13 标准校验），解析出的码不可靠就明确报错，不静默。
    2. 单位换算：金额按分、重量按克，统一转成 Decimal（金额量化到分）。
    3. 真实样本回放：拿采集的样本表逐条验证，准确率 100% 才算解析器可用。
    4. PLU 下发载荷：改价/新增商品触发下发，结构确定、可回执。

硬停止点（TC-6.1.1）：没有真实条码样本 → 解析器写不出来，生鲜模块不动工。
本模块格式参数全部可配（prefix/plu/value 长度），拿到样本调参即可，不改代码结构。
"""

import re
import sys
from decimal import Decimal
from pathlib import Path

_MONEY_DIR = Path(__file__).resolve().parents[2] / "ylb_base" / "models"
if str(_MONEY_DIR) not in sys.path:
    sys.path.insert(0, str(_MONEY_DIR))
import money  # noqa: E402

ZERO = money.ZERO


class ScaleFormat:
    """标签秤条码格式配置（按现场真实样本调参）。

    常见格式：前缀 + PLU码 + 重量/金额 + 校验位。
    value_kind="amount" 表示 value 段是金额（分），"weight" 表示重量（克）。
    """

    def __init__(self, prefixes=("01", "02"), prefix_len=2, plu_len=6,
                 value_len=5, value_kind="amount", check_digit="ean13"):
        self.prefixes = tuple(prefixes)
        self.prefix_len = prefix_len
        self.plu_len = plu_len
        self.value_len = value_len
        self.value_kind = value_kind
        self.check_digit = check_digit

    @property
    def total_len(self):
        return self.prefix_len + self.plu_len + self.value_len + 1  # +1 校验位


def _compute_check_digit(body):
    """按 mod-10（EAN 系列通用加权）计算校验位；仅实现已明确的算法。

    加权规则：从左起偶数索引位×1、奇数索引位×3（与 ylb_product 的 EAN-13 一致），
    校验位 = (10 - 加权和 % 10) % 10。标签码主体长度因秤而异，不写死为 12 位。
    """
    if not re.fullmatch(r"\d+", body or ""):
        raise ValueError("校验位计算要求纯数字串")
    digits = [int(c) for c in body]
    total = sum(d * (1 if i % 2 == 0 else 3) for i, d in enumerate(digits))
    return (10 - total % 10) % 10


def parse_label(code, fmt=None, verify_check=True):
    """解析一张标签秤条码。

    Args:
        code: 扫码枪读出的原始字符串。
        fmt: ScaleFormat，None 用默认配置。
        verify_check: 是否校验校验位（现场确认算法后开启）。

    Returns:
        dict: {plu, value, value_unit, raw, amount, weight}
              value_unit 为 "cent"（金额）或 "gram"（重量）。
    Raises:
        ValueError: 无法识别 / 格式不符 / 校验位错误——明确报错，绝不静默返回 None。
    """
    fmt = fmt or ScaleFormat()
    s = str(code or "").strip()
    if not any(s.startswith(p) for p in fmt.prefixes):
        raise ValueError("非称重标签码：前缀不匹配（ prefixes=%s ）" % (fmt.prefixes,))
    if not s.isdigit() or len(s) != fmt.total_len:
        raise ValueError("标签码格式不符：应为 %d 位纯数字，实际 %r" % (fmt.total_len, s))

    body = s[:-1]
    check = int(s[-1])
    if verify_check and fmt.check_digit == "ean13":
        expected = _compute_check_digit(body)
        if check != expected:
            raise ValueError("校验位错误：期望 %d，实际 %d（不静默放行）" % (expected, check))

    plu = s[fmt.prefix_len:fmt.prefix_len + fmt.plu_len]
    value_raw = s[fmt.prefix_len + fmt.plu_len:fmt.prefix_len + fmt.plu_len + fmt.value_len]
    value = int(value_raw)

    if fmt.value_kind == "amount":
        amount = money.quantize(Decimal(value) / Decimal("100"))
        weight = None
        unit = "cent"
    else:
        weight = Decimal(value) / Decimal("1000")  # 克 → 千克
        amount = None
        unit = "gram"
    return {
        "plu": plu,
        "value": value,
        "value_unit": unit,
        "amount": amount,
        "weight": weight,
        "raw": s,
    }


def replay_samples(samples, fmt=None, verify_check=True):
    """用真实采集样本回放解析器（TC-6.1.2 验收：准确率 100%）。

    Args:
        samples: [{raw, plu, amount|weight, ...}, ...] 已知标注的样本表。
    Returns:
        dict: {ok: 是否全对, total, passed, failures: [{raw, reason}...]}
    """
    passed, failures = 0, []
    for sample in (samples or []):
        raw = sample.get("raw")
        try:
            parsed = parse_label(raw, fmt=fmt, verify_check=verify_check)
            if parsed["plu"] != str(sample.get("plu")):
                raise ValueError("PLU 不符：解析 %s，标注 %s" % (parsed["plu"], sample.get("plu")))
            if "amount" in sample:
                if parsed["amount"] != money.quantize(sample["amount"]):
                    raise ValueError("金额不符：解析 %s，标注 %s"
                                     % (parsed["amount"], sample["amount"]))
            if "weight" in sample:
                if parsed["weight"] != Decimal(str(sample["weight"])):
                    raise ValueError("重量不符：解析 %s，标注 %s"
                                     % (parsed["weight"], sample["weight"]))
            passed += 1
        except ValueError as e:
            failures.append({"raw": raw, "reason": str(e)})
    total = len(samples or [])
    return {"ok": not failures, "total": total, "passed": passed, "failures": failures}


def build_plu_payload(product):
    """构造 PLU 下发载荷（TC-6.1.3）：商品资料 → 秤可接受的记录。

    Args:
        product: {plu, name, unit_price}
    Returns:
        dict: 下发记录，金额量化到分，字段确定便于回执比对。
    """
    plu = str(product.get("plu") or "").strip()
    if not plu:
        raise ValueError("PLU 不能为空")
    price = money.quantize(product.get("unit_price", ZERO))
    if price <= ZERO:
        raise ValueError("单价必须大于 0")
    return {
        "plu": plu,
        "name": str(product.get("name") or "").strip(),
        "unit_price": price,
        "op": "upsert",
    }


def apply_plu_result(payload, ack):
    """下发回执判定：成功才置 done，失败明确返回失败项供重试（不假装成功）。"""
    ok = bool(ack and ack.get("ok"))
    return {
        "ok": ok,
        "plu": payload["plu"],
        "status": "done" if ok else "failed",
        "error": None if ok else str((ack or {}).get("error", "无回执")),
    }
