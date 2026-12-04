"""硬件状态管理 + 打印/钱箱发送层：纯逻辑核心可测，网络 I/O 由调用方注入 sender。

依据 15-P3施工卡 TC-3.1.1（/status 状态）、TC-3.1.5（故障提示不静默失败）。

设计：依赖注入 sender（发送函数），核心重试/状态逻辑不碰真实 socket，
便于 CI 单测模拟"断连重试""离线提示"。
"""

from . import escpos


class HardwareStatus:
    """各硬件在线状态跟踪（/status 数据源）。"""

    def __init__(self):
        self._status = {
            "printer": "unknown",
            "drawer": "unknown",
            "scanner": "unknown",
            "scale": "unknown",
        }

    def set(self, name, state):
        """state: online / offline / unknown。"""
        if name in self._status:
            self._status[name] = state

    def get(self, name):
        return self._status.get(name, "unknown")

    def snapshot(self):
        """返回 /status 的完整快照 + 总体可用标记。"""
        return {
            **self._status,
            "ok": all(v == "online" for v in self._status.values()
                      if v != "unknown"),
        }


class DeliveryResult:
    """发送结果：成功/失败/重试次数/错误（失败可见）。"""

    def __init__(self, ok, attempts=1, error=""):
        self.ok = ok
        self.attempts = attempts
        self.error = error

    def as_dict(self):
        return {"ok": self.ok, "attempts": self.attempts, "error": self.error}


def send_with_retry(sender, payload, max_attempts=3, status=None, device="printer"):
    """带重试的发送，任何失败都返回明确结果，绝不静默吞掉。

    Args:
        sender: callable(payload) -> bool，成功 True/失败 False（抛异常视为失败）。
        payload: 要发送的字节流。
        max_attempts: 最大尝试次数。
        status: HardwareStatus 实例（可选），用于更新在线/离线。
        device: 设备名（更新状态用）。

    Returns:
        DeliveryResult
    """
    last_error = ""
    for attempt in range(1, max_attempts + 1):
        try:
            if sender(payload):
                if status:
                    status.set(device, "online")
                return DeliveryResult(True, attempts=attempt)
            last_error = f"发送返回失败（第 {attempt} 次）"
        except Exception as e:  # noqa: BLE001 - 外部 I/O 异常必须转成可见结果
            last_error = f"{type(e).__name__}: {e}"
    if status:
        status.set(device, "offline")
    return DeliveryResult(False, attempts=max_attempts, error=last_error)


def print_receipt(sender, order, status=None, encoding="gbk", max_attempts=3):
    """打印小票（TC-3.1.2）：构造字节流 + 重试发送。"""
    payload = escpos.build_receipt(order, encoding=encoding)
    return send_with_retry(sender, payload, max_attempts, status, device="printer")


def print_and_open_drawer(sender, order, status=None, encoding="gbk", max_attempts=3):
    """结账动作（TC-3.1.2+3.1.3）：打印 + 弹钱箱，一次发送。

    钱箱弹不出 → TC-3.1.3 停止条件，这里返回 ok=False 让上层明确拦截。
    """
    payload = escpos.build_receipt_with_drawer(order, encoding=encoding)
    return send_with_retry(sender, payload, max_attempts, status, device="drawer")
