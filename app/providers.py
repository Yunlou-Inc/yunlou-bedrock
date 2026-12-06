"""合规适配器边界：支付/税控/硬件 provider 的接口契约 + 注册表。

用户已确认的外部前提（原始对话消息15、23）：
    - 支付：走持牌聚合网关（微信/支付宝/银联），商户号可按门店/POS 分配。
    - 税控：走持牌服务商 / 电子发票平台，不自研底层，红冲由服务商兜底。
    - 硬件：标签秤/条码秤（寺冈/托利多/石田等）、网口小票机（研科/Epson）、
      HID 扫码枪、端口打印钱箱，型号清单已确认。
    - 资质：食品经营许可 / 微信认证 / 备案均已具备。

本模块把这些"已确认前提"固化为清晰接口契约 + 注册表：
    - 没绑定 provider → 明确拒绝（"未配置 provider，禁止收款/开票"），绝不伪造成功。
    - 具体 SDK / 商户号 / 证书是"注入"进来的，由运维在部署时提供，不写死在代码里。
    - 每个接口都给出对接需实现的方法签名，服务商 SDK 到位后按签名实现即可接入。

这让"等合同/SDK"变成一个有明确边界的工程接口，而不是一句空话。
"""

from pathlib import Path

_ROOT = Path(__file__).resolve().parent


class ProviderNotConfigured(Exception):
    """provider 未绑定或不支持——明确拒绝，绝不降级为假成功。"""

    def __init__(self, kind, tenant_id):
        self.kind = kind
        self.tenant_id = tenant_id
        super().__init__("%s provider 未配置（租户 %s）：禁止继续，需先绑定持牌服务商"
                         % (kind, tenant_id))


class ProviderRegistry:
    """按租户注册/获取 provider 实例。

    provider 是实现了约定方法的对象（支付/税控/硬件各有契约，见下方 Doc）。
    注册表只存"注入进来的实例"，不自己实现任何资金/发票逻辑。
    """

    def __init__(self):
        self._providers = {}

    def register(self, kind, tenant_id, provider):
        """注册一个 provider。kind ∈ {payment, fiscal, hardware}。"""
        if kind not in ("payment", "fiscal", "hardware"):
            raise ValueError("未知 provider 类型：%s" % kind)
        if not str(tenant_id or "").strip():
            raise ValueError("tenant_id 不能为空")
        self._providers[(kind, str(tenant_id))] = provider

    def get(self, kind, tenant_id):
        key = (kind, str(tenant_id))
        provider = self._providers.get(key)
        if provider is None:
            raise ProviderNotConfigured(kind, tenant_id)
        return provider

    def configured(self, kind, tenant_id):
        return (kind, str(tenant_id)) in self._providers


# ---- provider 接口契约（服务商 SDK 到位后按签名实现）-----------------------

class PaymentProviderContract:
    """持牌聚合支付网关契约。

    需实现：
        create_payment(tenant_id, order_no, amount) -> dict
            # 调用网关下单，返回 {external_txn, pay_url, status:'pending'}
        verify_callback(tenant_id, payload, signature) -> dict
            # 验签网关回调，返回 {external_txn, status, paid_amount}；验签失败必须抛错
        query(tenant_id, external_txn) -> dict
            # 主动查单，返回 {status, paid_amount}，用于超时补偿
        refund(tenant_id, external_txn, amount, reason) -> dict
            # 退款，返回 {refund_id, status}
    纪律：本契约绝不实现资金池、绝不落本地资金账到"已成功"，一切以网关为准。
    """

    def create_payment(self, tenant_id, order_no, amount):
        raise NotImplementedError

    def verify_callback(self, tenant_id, payload, signature):
        raise NotImplementedError

    def query(self, tenant_id, external_txn):
        raise NotImplementedError

    def refund(self, tenant_id, external_txn, amount, reason):
        raise NotImplementedError


class FiscalProviderContract:
    """持牌税控服务商 / 电子发票平台契约。

    需实现：
        issue(tenant_id, order_no, amount, buyer_info) -> dict
            # 开票，返回 {invoice_no, code, status}
        reverse(tenant_id, invoice_no, reason) -> dict
            # 红冲，由服务商兜底规则，返回 {status}
        query(tenant_id, invoice_no) -> dict
            # 查票状态
    纪律：发票开不出 → 结算结果标记异常，不上线；红冲规则由服务商决定，不自研。
    """

    def issue(self, tenant_id, order_no, amount, buyer_info):
        raise NotImplementedError

    def reverse(self, tenant_id, invoice_no, reason):
        raise NotImplementedError

    def query(self, tenant_id, invoice_no):
        raise NotImplementedError


class HardwareProviderContract:
    """硬件桥接契约（对接 bridge/ 已有的 escpos/scanner）。

    需实现：
        print_receipt(tenant_id, receipt_bytes) -> bool
        open_drawer(tenant_id) -> bool
        push_plu(tenant_id, plu_rows) -> dict   # 标签秤 PLU 下发
        read_scale(tenant_id) -> dict           # 读秤重量/条码
    型号限定在 config.py 已确认清单内；新型号需人工登记。
    """

    def print_receipt(self, tenant_id, receipt_bytes):
        raise NotImplementedError

    def open_drawer(self, tenant_id):
        raise NotImplementedError

    def push_plu(self, tenant_id, plu_rows):
        raise NotImplementedError

    def read_scale(self, tenant_id):
        raise NotImplementedError


class NoopHardwareProvider(HardwareProviderContract):
    """仅用于本地演示/单测：记录调用，不驱动真机。绝不用于生产。"""

    def __init__(self):
        self.calls = []

    def print_receipt(self, tenant_id, receipt_bytes):
        self.calls.append(("print_receipt", tenant_id, len(receipt_bytes)))
        return True

    def open_drawer(self, tenant_id):
        self.calls.append(("open_drawer", tenant_id))
        return True

    def push_plu(self, tenant_id, plu_rows):
        self.calls.append(("push_plu", tenant_id, len(plu_rows)))
        return {"ok": True, "count": len(plu_rows)}

    def read_scale(self, tenant_id):
        self.calls.append(("read_scale", tenant_id))
        return {"weight": "0.000", "barcode": None, "demo": True}
