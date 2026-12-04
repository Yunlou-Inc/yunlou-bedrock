"""支付网关 provider 抽象（合规边界）。

铁律（15-P3施工卡 TC-3.2.1、07 号红线）：
    - 走持牌聚合机构，不自建资金池，不碰沉淀资金。
    - 密钥从环境变量读，绝不入库（28 号安全方案）。
    - 本模块只封装"下单/查单/退款/验签"四类调用契约，不碰钱的实际转移。

真实对接由支付服务商 SDK/API 实现；这里给出可运行的骨架与明确降级：
未配置凭证时返回不可用，绝不假装成功（失败可见）。
"""

import os


def _config():
    return {
        "provider": os.environ.get("PAY_PROVIDER", ""),
        "merchant_id": os.environ.get("PAY_MERCHANT_ID", ""),
        "api_key": os.environ.get("PAY_API_KEY", ""),
    }


def is_configured():
    """凭证是否齐备（缺一不可）。"""
    cfg = _config()
    return bool(cfg["provider"] and cfg["merchant_id"] and cfg["api_key"])


def verify_callback_sign(payload, sign, external_txn):
    """回调验签（TC-3.2.3）。

    真实实现用服务商提供的签名算法（HMAC/RSA），密钥来自环境变量。
    骨架：未配置凭证时拒绝（False）；配置后由服务商 SDK 校验。
    """
    cfg = _config()
    if not is_configured():
        return False
    # 落地：按 cfg['provider'] 分派到对应服务商 SDK 的验签实现。
    # 这里不硬编码任何签名算法（防止半成品验签造成安全假象）。
    raise NotImplementedError(
        "回调验签须按支付服务商 SDK 实现（见 TC-3.2.1）；当前为骨架，拒绝放行"
    )


def query_payment(out_trade_no, external_txn):
    """查单（TC-3.2.4）。

    Returns:
        dict: {found: bool, result: success/failed, external_txn: str}
    """
    if not is_configured():
        return {"found": False, "error": "支付网关未配置"}
    raise NotImplementedError("查单须按支付服务商 SDK 实现（见 TC-3.2.4）")


def refund_payment(external_txn, amount, out_trade_no):
    """退款（TC-3.2.6）：原路退回。

    Returns:
        dict: {ok: bool, refund_txn: str, error: str}
    """
    if not is_configured():
        return {"ok": False, "error": "支付网关未配置"}
    raise NotImplementedError("退款须按支付服务商 SDK 实现（见 TC-3.2.6）")
