"""云楼·磐石 硬件桥接服务（本地 HTTP，FastAPI）。

依据 10-模块与接口规划 3.3 契约：
    POST /print/receipt   发送小票内容（ESC/POS）
    POST /drawer/open     弹钱箱
    POST /scale/plu       下发 PLU 到秤（生鲜预留，P6）
    GET  /scale/read      读秤重量（计价秤备用，标签秤不用）
    GET  /status          硬件在线状态
依据 15-P3施工卡 TC-3.1.1：可运行服务 + 崩溃自动重启（由部署层 supervisor 兜底，见 deploy/）。

启动：
    uvicorn bridge.main:app --host 127.0.0.1 --port 8765

安全：仅监听本地 127.0.0.1，不暴露公网（见 28-安全与权限方案）。
"""

from fastapi import FastAPI
from pydantic import BaseModel

from . import escpos, hardware, senders

app = FastAPI(title="云楼·磐石硬件桥接", version="1.0")
_status = hardware.HardwareStatus()
_sender = None


def _get_sender():
    """惰性创建 sender（避免 import 时就要连硬件）。"""
    global _sender
    if _sender is None:
        _sender = senders.tcp_sender()
    return _sender


class ReceiptIn(BaseModel):
    order: dict
    open_drawer: bool = False
    encoding: str = "gbk"


class DrawerIn(BaseModel):
    connector: int = 0
    t1: int = 25
    t2: int = 250


class PluIn(BaseModel):
    items: list


@app.get("/")
def root():
    return {"service": "ylb-hardware-bridge", "version": "1.0"}


@app.get("/status")
def status():
    """TC-3.1.1：返回各硬件在线状态。"""
    return _status.snapshot()


@app.post("/print/receipt")
def print_receipt(body: ReceiptIn):
    """TC-3.1.2：打印小票。可选同时弹钱箱。"""
    if body.open_drawer:
        result = hardware.print_and_open_drawer(
            _get_sender(), body.order, status=_status, encoding=body.encoding
        )
    else:
        result = hardware.print_receipt(
            _get_sender(), body.order, status=_status, encoding=body.encoding
        )
    return result.as_dict()


@app.post("/drawer/open")
def open_drawer(body: DrawerIn):
    """TC-3.1.3：弹钱箱（独立指令，端口打印模式）。"""
    payload = escpos.open_drawer(
        connector=body.connector, t1=body.t1, t2=body.t2
    )
    result = hardware.send_with_retry(
        _get_sender(), payload, status=_status, device="drawer"
    )
    return result.as_dict()


@app.post("/scale/plu")
def scale_plu(body: PluIn):
    """生鲜预留（P6）：下发 PLU 到标签秤。

    P3 不实现具体协议（型号/协议未定，见 07 号待确认清单），明确返回"未实现"，
    不假装成功——失败可见纪律。真实协议待 P6 拿到型号后落地。
    """
    return {
        "ok": False,
        "error": "PLU 下发为 P6 功能，需先确认秤型号与协议（07 号待确认清单）",
        "items_received": len(body.items),
    }


@app.get("/scale/read")
def scale_read():
    """计价秤备用接口；标签秤方案不用（见 07 号），明确返回不可用。"""
    return {"ok": False, "error": "标签秤方案不读秤重量；计价秤读取为预留接口"}
