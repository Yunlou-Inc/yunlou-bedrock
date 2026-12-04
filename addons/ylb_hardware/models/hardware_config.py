"""硬件桥接配置 + 客户端调用封装（TC-3.1.1/3.1.2/3.1.3/3.1.5）。

Odoo 侧只负责：配置桥接地址、组装请求、调用本地 HTTP、把失败明确暴露给 POS。
真正的 ESC/POS 指令与重试逻辑在 bridge/ 服务里（见 10 号 3.3 契约）。

失败可见（10 号原则 4）：桥接不可达/打印失败时不静默吞掉，返回明确错误供 POS 提示。
"""

import json
import urllib.error
import urllib.request

from odoo import fields, models


class HardwareConfig(models.Model):
    _name = "ylb.hardware.config"
    _description = "磐石硬件桥接配置"

    name = fields.Char(string="名称", default="本机硬件桥接")
    bridge_url = fields.Char(
        string="桥接服务地址",
        default="http://127.0.0.1:8765",
        help="本地硬件桥接服务根地址（仅监听 localhost，见 28 号安全方案）",
    )
    timeout = fields.Integer(string="超时（秒）", default=5)
    active = fields.Boolean(string="启用", default=True)

    def _get_config(self):
        config = self.search([("active", "=", True)], limit=1)
        if not config:
            config = self.create({})
        return config

    def _call(self, path, payload=None, method="GET"):
        """调用桥接服务，返回 (ok, data)。任何失败都转成明确错误。"""
        self.ensure_one()
        url = self.bridge_url.rstrip("/") + path
        data = None
        headers = {"Content-Type": "application/json"}
        if payload is not None:
            data = json.dumps(payload).encode("utf-8")
        req = urllib.request.Request(url, data=data, headers=headers, method=method)
        try:
            with urllib.request.urlopen(req, timeout=self.timeout) as resp:
                body = resp.read().decode("utf-8")
                return True, json.loads(body) if body else {}
        except urllib.error.HTTPError as e:
            return False, {"error": f"桥接 HTTP 错误 {e.code}"}
        except urllib.error.URLError as e:
            # TC-3.1.5：硬件离线明确提示，不静默失败
            return False, {"error": f"桥接服务离线：{e.reason}"}
        except Exception as e:  # noqa: BLE001
            return False, {"error": f"桥接调用异常：{type(e).__name__}: {e}"}

    def status(self):
        """TC-3.1.5：取硬件状态，供 POS 显示。"""
        ok, data = self._call("/status", method="GET")
        return {"ok": ok, **(data if isinstance(data, dict) else {})}

    def print_receipt(self, order, open_drawer=True):
        """TC-3.1.2/3.1.3：打印小票并弹钱箱。"""
        ok, data = self._call(
            "/print/receipt",
            {"order": order, "open_drawer": open_drawer},
            method="POST",
        )
        return {"ok": ok, **(data if isinstance(data, dict) else {})}

    def open_drawer(self):
        """TC-3.1.3：单独弹钱箱。"""
        ok, data = self._call("/drawer/open", {}, method="POST")
        return {"ok": ok, **(data if isinstance(data, dict) else {})}
