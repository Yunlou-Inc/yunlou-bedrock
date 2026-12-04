"""税控服务商 provider 抽象（合规边界）。

铁律（15-P3施工卡 TC-3.3.1）：
    - 不自研税控底层；选持牌服务商（航天信息/百望/票易通等）。
    - 红冲规则由服务商按最新政策兜底（含部分红冲/跨月红冲）。
    - 密钥从环境变量读，绝不入库。
    - 开不出发票不上线：未配置/未实现时明确拒绝，绝不假装成功。
"""

import os


def _config():
    return {
        "provider": os.environ.get("TAX_PROVIDER", ""),
        "api_key": os.environ.get("TAX_API_KEY", ""),
        "sandbox": os.environ.get("TAX_SANDBOX", "true").lower() == "true",
    }


def is_configured():
    cfg = _config()
    return bool(cfg["provider"] and cfg["api_key"])


def issue_invoice(order_info):
    """开票（TC-3.3.2）：调服务商开票接口。

    Returns:
        dict: {ok, invoice_no, error}
    """
    if not is_configured():
        return {"ok": False, "error": "税控服务商未配置"}
    raise NotImplementedError("开票须按税控服务商 SDK 实现（见 TC-3.3.2）")


def reverse_invoice(invoice_no, amount, reason):
    """红冲（TC-3.3.3）：调服务商红冲接口，规则由服务商兜底。

    Returns:
        dict: {allowed: bool, reason, reverse_no}
        allowed 由服务商按最新政策判定（本方不自研规则）。
    """
    if not is_configured():
        return {"allowed": False, "reason": "税控服务商未配置"}
    raise NotImplementedError("红冲须按税控服务商 SDK 实现（见 TC-3.3.3）")
