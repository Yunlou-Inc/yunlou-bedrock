"""真实硬件 sender：网口小票机（TCP）+ 钱箱（经小票机 ESC/POS）。

依据 15-P3施工卡 TC-3.1.2（网口 ESC/POS）。

注意：本文件依赖标准库 socket，不依赖 Odoo；真实设备的地址/端口从环境变量读取，
现场联调（TC-3.1.2/3.1.3）才算验收，CI 只测 escpos/hardware 的纯逻辑部分。
"""

import os
import socket


def tcp_sender(host=None, port=None, timeout=3.0):
    """生成一个 sender(payload)->bool，TCP 连接网口小票机发送字节流。

    优先用传入参数，否则读环境变量 PRINTER_HOST / PRINTER_PORT。
    """
    host = host or os.environ.get("PRINTER_HOST", "127.0.0.1")
    port = int(port or os.environ.get("PRINTER_PORT", "9100"))
    timeout = float(timeout)

    def _send(payload):
        with socket.create_connection((host, port), timeout=timeout) as sock:
            sock.sendall(payload)
        return True

    return _send


def noop_sender(payload):
    """空 sender，供无硬件的开发环境冒烟测试（不算验收，见施工卡"模拟器不算"）。"""
    return True
