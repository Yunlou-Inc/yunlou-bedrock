"""条码工具：纯逻辑，不依赖 Odoo，可在 CI 中直接单测。

依据 14-P2施工卡 TC-2.1.3：条码全局唯一，POS 扫码精确定位商品。
依据 10-模块与接口规划 接口设计原则 1：服务端权威。

设计要点：
    - 条码只做规范化（去空白），不擅自改写内容，避免把两个不同码归一。
    - 校验函数返回 (是否合法, 规范化后的码, 错误原因)，调用方据此给明确反馈。
"""

import re

# 常见商品条码：EAN-13(13位)、EAN-8(8位)、UPC-A(12位)，
# 以及店内码（通常以 2 开头的一段数字）。这里只约束"由数字组成且长度合理"，
# 不强制具体位长，因为店内码/称重标签码格式各家不同（见 07-硬件适配方案）。
_MIN_LEN = 6
_MAX_LEN = 20


def normalize(code):
    """规范化条码：转为字符串并去除首尾空白。"""
    if code is None:
        return ""
    return str(code).strip()


def validate(code):
    """校验条码合法性。

    Returns:
        (bool, str, str): (是否合法, 规范化条码, 错误原因)。
    """
    normalized = normalize(code)
    if not normalized:
        return False, normalized, "条码为空"
    if not re.fullmatch(r"[0-9A-Za-z\-]+", normalized):
        return False, normalized, "条码含非法字符（只允许数字、字母、连字符）"
    if len(normalized) < _MIN_LEN or len(normalized) > _MAX_LEN:
        return False, normalized, f"条码长度需在 {_MIN_LEN}-{_MAX_LEN} 之间"
    return True, normalized, ""


def ean13_check_digit(body12):
    """计算 EAN-13 的第 13 位校验位（供导入时校验标准条码）。

    Args:
        body12: 前 12 位数字字符串。
    Returns:
        str: 校验位字符；输入非法返回空串。
    """
    s = normalize(body12)
    if not re.fullmatch(r"\d{12}", s):
        return ""
    digits = [int(c) for c in s]
    # 从左到右，偶数位(0,2,4...)乘1，奇数位乘3
    total = sum(d * (1 if i % 2 == 0 else 3) for i, d in enumerate(digits))
    return str((10 - total % 10) % 10)


def validate_ean13(code):
    """完整校验一个 13 位 EAN 条码（含校验位）。"""
    s = normalize(code)
    if not re.fullmatch(r"\d{13}", s):
        return False, "非 13 位数字"
    expected = ean13_check_digit(s[:12])
    return (s[12] == expected), f"校验位应为 {expected}"
