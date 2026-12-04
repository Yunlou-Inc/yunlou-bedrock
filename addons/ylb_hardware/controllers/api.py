"""硬件状态查询接口（供 POS 端显示硬件在线状态，TC-3.1.5）。

    GET /ylb/api/hardware/status
"""

from odoo import http
from odoo.http import request


class YlbHardwareApi(http.Controller):

    @http.route("/ylb/api/hardware/status", type="json", auth="user", methods=["GET"])
    def hardware_status(self, **kw):
        config = request.env["ylb.hardware.config"].sudo()._get_config()
        return config.status()
