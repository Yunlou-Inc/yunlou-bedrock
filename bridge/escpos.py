"""ESC/POS 指令生成器：纯逻辑，不依赖硬件、不依赖 Odoo，可在 CI 中直接单测。

依据 15-P3施工卡 TC-3.1.2（网口小票机 ESC/POS）、TC-3.1.3（端口打印钱箱 kick drawer）。

设计要点：
    - 只负责把"语义内容"转成 ESC/POS 字节流，不负责网络发送（发送在 printer.py）。
    - 中文不乱码的关键：小票机需支持 GBK/UTF-8，这里用可配置的编码（默认 gbk），
      单测用字节断言验证指令结构，真实打印由 TC-3.1.2 现场验收。
    - 钱箱弹箱用 ESC/POS 标准 kick drawer 指令：ESC p 0 t1 t2（pulse）。
"""

# ESC/POS 控制字节
ESC = b"\x1b"
GS = b"\x1d"
LF = b"\n"

# 对齐
ALIGN_LEFT = b"\x00"
ALIGN_CENTER = b"\x01"
ALIGN_RIGHT = b"\x02"

# 钱箱弹箱：ESC p m t1 t2
# m=0 表示第 1 个抽屉连接器（多数钱箱接小票机的 drawer 口）
# t1/t2 为脉冲宽度（单位 ms/2），典型 t1=25, t2=250
DRAWER_CONNECTOR_1 = 0
DRAWER_CONNECTOR_2 = 1


def init():
    """初始化打印机：ESC @。"""
    return ESC + b"@"


def align(mode):
    """设置对齐方式：ESC a n。"""
    return ESC + b"a" + mode


def bold(on=True):
    """设置加粗：ESC E n。"""
    return ESC + b"E" + (b"\x01" if on else b"\x00")


def font_size(width=1, height=1):
    """设置字符大小：GS ! n（n 高4位=宽倍数-1，低4位=高倍数-1）。"""
    n = ((width - 1) << 4) | (height - 1)
    return GS + b"!" + bytes([n & 0xFF])


def text(s, encoding="gbk"):
    """把字符串编码成字节（不自动换行）。"""
    if isinstance(s, bytes):
        return s
    return s.encode(encoding, errors="replace")


def line(s="", encoding="gbk"):
    """输出一行（自动补 LF）。"""
    return text(s, encoding) + LF


def separator(char="-", width=32, encoding="gbk"):
    """分隔线。"""
    return line(char * width, encoding)


def cut(partial=True):
    """切纸：GS V 1（半切）/ GS V 0（全切）。"""
    return GS + b"V" + (b"\x01" if partial else b"\x00")


def open_drawer(connector=DRAWER_CONNECTOR_1, t1=25, t2=250):
    """弹钱箱：ESC p m t1 t2。

    端口打印模式下钱箱接小票机的 drawer 口，发此指令即可弹开。
    TC-3.1.3 要求"每笔结账必弹钱箱"，本指令是核心。
    """
    m = 0 if connector == DRAWER_CONNECTOR_1 else 1
    return ESC + b"p" + bytes([m, t1 & 0xFF, t2 & 0xFF])


def build_receipt(order, encoding="gbk", width=32):
    """按小票语义生成完整字节流（TC-3.1.2 内容要求）。

    Args:
        order: dict，含 shop_name/order_no/date/cashier/lines/total/paid/change/balance。
        lines: [{name, qty, price, subtotal}, ...]
        encoding: 小票机编码（默认 gbk，防中文乱码）。
        width: 每行字符宽度（58mm 约 32 字符）。

    Returns:
        bytes: 可直接发往网口小票机的完整 ESC/POS 字节流。
    """
    buf = bytearray()
    buf += init()

    # 店名居中放大
    buf += align(ALIGN_CENTER)
    buf += font_size(2, 2)
    buf += line(order.get("shop_name", "云楼·磐石"), encoding)
    buf += font_size(1, 1)
    buf += separator("=", width, encoding)

    # 单号/时间/收银员
    buf += align(ALIGN_LEFT)
    buf += line(f"单号:{order.get('order_no', '')}", encoding)
    buf += line(f"时间:{order.get('date', '')}", encoding)
    buf += line(f"收银:{order.get('cashier', '')}", encoding)
    buf += separator("-", width, encoding)

    # 明细：品名 + 数量×单价 + 小计（简化为单行，超宽截断由终端处理）
    for ln in order.get("lines", []):
        buf += line(
            f"{ln.get('name', '')}  {ln.get('qty', 0)}x{ln.get('price', 0)}"
            f"={ln.get('subtotal', 0)}",
            encoding,
        )

    buf += separator("-", width, encoding)

    # 优惠（若有）
    discount = order.get("discount", 0)
    if discount:
        buf += line(f"优惠:-{discount}", encoding)

    # 合计/应收/余额（余额抵扣场景，见 TC-3.1.2）
    buf += align(ALIGN_RIGHT)
    buf += bold(True)
    buf += line(f"合计:{order.get('total', 0)}", encoding)
    buf += bold(False)
    paid = order.get("paid", 0)
    if paid:
        buf += line(f"收款:{paid}", encoding)
        buf += line(f"找零:{order.get('change', 0)}", encoding)
    balance = order.get("balance", 0)
    if balance:
        buf += line(f"余额抵扣:{balance}", encoding)
    buf += line(order.get("footer", "谢谢惠顾"), encoding)

    buf += cut(partial=True)
    return bytes(buf)


def build_receipt_with_drawer(order, encoding="gbk", width=32):
    """打印小票并弹钱箱（结账动作，TC-3.1.2 + TC-3.1.3）。"""
    return build_receipt(order, encoding, width) + open_drawer()
