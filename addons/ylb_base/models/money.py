"""金额工具：云楼·磐石所有金额计算的唯一入口。

纪律（见 11-数据模型.md 一致性约束 5、12-工程规范.md）：
    - 金额一律用 Decimal，禁止 float 参与计算。
    - 本模块不依赖 Odoo，可在 CI 中纯 Python 单测。
    - Odoo 的 Monetary/Float 字段在读写边界做显式转换，转换规则集中在此。

设计要点：
    - 从 float 构造 Decimal 时必须经由 str，避免二进制浮点误差（如 0.1）。
    - 金额统一量化到 2 位小数（人民币分），舍入用 ROUND_HALF_UP。
"""

from decimal import Decimal, ROUND_HALF_UP, ROUND_DOWN

# 人民币最小单位：分
CENT = Decimal("0.01")
ZERO = Decimal("0")


def to_decimal(value) -> Decimal:
    """把任意常见数值安全地转成 Decimal。

    严禁直接 Decimal(float)——会带入二进制误差。
    字符串/int/Decimal 直接转；float 先转 str 再转，保证十进制语义。

    Args:
        value: str/int/Decimal/float 之一。

    Returns:
        Decimal: 未量化的精确十进制值。
    """
    if isinstance(value, Decimal):
        return value
    if isinstance(value, float):
        # 经由 str，避免 Decimal(0.1) 得到 0.1000000000000000055...
        return Decimal(str(value))
    return Decimal(str(value))


def quantize(value) -> Decimal:
    """按人民币分量化金额（四舍五入，ROUND_HALF_UP）。

    Args:
        value: 可被 to_decimal 处理的数值。

    Returns:
        Decimal: 精确到分的金额。
    """
    return to_decimal(value).quantize(CENT, rounding=ROUND_HALF_UP)


def add(*values) -> Decimal:
    """金额求和并量化。"""
    total = ZERO
    for v in values:
        total += to_decimal(v)
    return quantize(total)


def subtract(a, b) -> Decimal:
    """a - b 并量化。"""
    return quantize(to_decimal(a) - to_decimal(b))


def multiply(amount, qty) -> Decimal:
    """金额 × 数量并量化（用于行小计）。qty 可为整数或Decimal重量。"""
    return quantize(to_decimal(amount) * to_decimal(qty))


def allocate_discount(total_discount, line_amounts):
    """把订单级优惠按行金额比例分摊到各行（可追溯分摊模型的底座）。

    采用"最大余数法"保证分摊之和严格等于 total_discount，不产生差一分的问题。
    见 11-数据模型.md 2.2：优惠按行记录，退单按行回退。

    Args:
        total_discount: 订单总优惠额。
        line_amounts: 各行原始金额列表。

    Returns:
        List[Decimal]: 与 line_amounts 等长、顺序对应的各行优惠额，之和 == 量化后的总优惠。

    Example:
        >>> allocate_discount("0.05", ["0.10", "0.10", "0.10"])
        [Decimal('0.02'), Decimal('0.02'), Decimal('0.01')]
    """
    disc = quantize(total_discount)
    amounts = [to_decimal(a) for a in line_amounts]
    base = sum(amounts)
    if base == ZERO:
        return [ZERO for _ in amounts]

    # 按比例算原始分摊（未量化）
    raw = [disc * a / base for a in amounts]
    floored = [r.quantize(CENT, rounding=ROUND_DOWN) for r in raw]
    remainder = disc - sum(floored)

    # 把剩余的分，按小数余数从大到小依次补 1 分
    order = sorted(range(len(raw)), key=lambda i: (raw[i] - floored[i]), reverse=True)
    steps = int((remainder / CENT).to_integral_value())
    for i in order[:steps]:
        floored[i] += CENT
    return floored


def to_odoo(value) -> float:
    """Decimal → Odoo Monetary/Float 字段的写入边界。

    仅在落库时转换为 float；计算全程不得调用本函数。
    """
    return float(quantize(value))


def from_odoo(value) -> Decimal:
    """Odoo Monetary/Float 字段 → Decimal 的读取边界。

    读取后立刻转为 Decimal，后续计算都在 Decimal 域进行。
    """
    return to_decimal(value)
