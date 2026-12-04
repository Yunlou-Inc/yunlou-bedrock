"""发票与红冲状态机纯逻辑：不依赖 Odoo、不自研税控底层，可在 CI 中单测。

依据 15-P3施工卡 WP-3.3（TC-3.3.2~3.3.4）、11 号 2.2（红冲凭证串联）。

合规红线（写在逻辑里，别让工程同学踩）：
    - 不自研税控底层；开票/红冲的具体规则由服务商按最新政策兜底。
      本模块只管"状态扭转 + 金额守恒 + 留痕 + 凭证串联"，不判定税法规则。
    - 部分红冲 / 跨月红冲是否允许，全部由服务商结果驱动（service_decision 入参），
      本模块不自行假设"允许跨月"之类规则。
    - 开不出发票不上线：开票失败明确返回，不自动放行。

状态机（invoice.status）：
    draft（草稿）→ issued（已开票）→ reversed（已红冲，全额）
    issued → partial_reversed（部分红冲）→ reversed（余额退完）
    issued/reversed → 生成财务凭证（voucher，见 TC-3.3.4）

金额守恒：Σ(红冲金额) <= 开票金额；全额红冲后净额为 0。
"""

import sys as _sys
from decimal import Decimal
from pathlib import Path as _Path

_MONEY_DIR = _Path(__file__).resolve().parents[2] / "ylb_base" / "models"
if str(_MONEY_DIR) not in _sys.path:
    _sys.path.insert(0, str(_MONEY_DIR))
import money  # noqa: E402

ZERO = money.ZERO

STATUS_DRAFT = "draft"
STATUS_ISSUED = "issued"
STATUS_PARTIAL = "partial_reversed"
STATUS_REVERSED = "reversed"
STATUS_FAILED = "failed"


def new_invoice(order_no, amount, tax_amount=None):
    """创建发票草稿（订单完成后开票，TC-3.3.2）。"""
    return {
        "order_no": order_no,
        "invoice_no": "",
        "amount": money.quantize(amount),
        "tax_amount": money.quantize(tax_amount) if tax_amount is not None else ZERO,
        "status": STATUS_DRAFT,
        "reversed_amount": ZERO,
        "reverse_records": [],
    }


def on_issue(invoice, service_result, invoice_no=""):
    """开票结果回写（TC-3.3.2）。

    Args:
        service_result: "success"/"failed" —— 服务商开票结果（不自行判定税法规则）。
        invoice_no: 服务商返回的发票号码。

    Returns:
        (新invoice, 决策)。决策 ok=False 时明确不放行（开不出发票不上线）。
    """
    inv = dict(invoice)
    inv["reverse_records"] = list(invoice.get("reverse_records", []))
    if inv["status"] not in (STATUS_DRAFT, STATUS_FAILED):
        return inv, {"ok": False, "error": "当前状态不可开票", "allow_pass": False}
    if str(service_result).lower() not in ("success", "ok"):
        inv["status"] = STATUS_FAILED
        # 失败可见，不自动放行（合规红线）
        return inv, {"ok": False, "error": "开票失败，禁止放行", "allow_pass": False}
    inv["status"] = STATUS_ISSUED
    inv["invoice_no"] = invoice_no
    return inv, {"ok": True, "allow_pass": True, "invoice_no": invoice_no}


def on_reverse(invoice, amount, service_decision, reverse_no=""):
    """红冲（TC-3.3.3）：调用服务商红冲，按其结果回写状态。

    Args:
        invoice: 已开票的发票 dict。
        amount: 本次红冲金额（部分红冲 <= 开票额）。
        service_decision: dict，服务商红冲结果：
            {"allowed": bool, "reason": str} —— 是否允许红冲由服务商按政策判定，
            本模块绝不自行假设规则。allowed=False 时红冲失败、状态不变。
        reverse_no: 服务商红字发票号码。

    Returns:
        (新invoice, 决策)。
    """
    inv = dict(invoice)
    inv["reverse_records"] = list(invoice.get("reverse_records", []))
    if inv["status"] not in (STATUS_ISSUED, STATUS_PARTIAL):
        return inv, {"ok": False, "error": "当前状态不可红冲"}
    if not service_decision.get("allowed"):
        # 服务商说不行就不行（规则兜底），不自动放行
        return inv, {
            "ok": False,
            "error": f"服务商拒绝红冲：{service_decision.get('reason', '未知原因')}",
        }

    amount = money.quantize(amount)
    if amount <= ZERO:
        return inv, {"ok": False, "error": "红冲额必须大于 0"}
    already = money.to_decimal(inv["reversed_amount"])
    if already + amount > inv["amount"]:
        return inv, {"ok": False, "error": "累计红冲额不得超过开票金额"}

    new_reversed = money.quantize(already + amount)
    inv["reversed_amount"] = new_reversed
    inv["reverse_records"].append({
        "reverse_no": reverse_no,
        "amount": amount,
    })
    # 全额红冲才转 reversed；部分红冲转 partial_reversed
    inv["status"] = STATUS_REVERSED if new_reversed == inv["amount"] else STATUS_PARTIAL
    return inv, {
        "ok": True,
        "status": inv["status"],
        "net_amount": money.quantize(inv["amount"] - new_reversed),
        "reverse_no": reverse_no,
    }


def build_voucher(invoice, payment_net, order_no=""):
    """财务凭证串联（TC-3.3.4）：订单→支付→发票→红冲 → 凭证草稿。

    Args:
        invoice: 发票 dict。
        payment_net: 支付净额（成功额 - 退款额，来自 payment_ledger.payment_balance）。
        order_no: 订单号（默认取发票上的）。

    Returns:
        dict: 凭证草稿（借贷方向按净额），供 Odoo 落 account.move 草稿。
    """
    net_invoice = money.quantize(
        money.to_decimal(invoice["amount"]) - money.to_decimal(invoice["reversed_amount"])
    )
    pay = money.quantize(payment_net)
    # 发票净额应等于支付净额（对得上才生成凭证，否则挂差异）
    matched = net_invoice == pay
    return {
        "order_no": order_no or invoice["order_no"],
        "invoice_no": invoice["invoice_no"],
        "invoice_net": net_invoice,
        "payment_net": pay,
        "matched": matched,
        "diff": money.quantize(net_invoice - pay),
        "status": "draft" if matched else "mismatch",
        "lines": [
            {"account": "主营业务收入", "amount": net_invoice, "direction": "credit"},
            {"account": "应收/收款", "amount": pay, "direction": "debit"},
        ],
    }


def verify_voucher_chain(voucher, invoice, payment_net):
    """凭证链校验（硬门禁）：发票净额 = 支付净额 = 凭证金额，差异为 0。"""
    inv_net = money.quantize(
        money.to_decimal(invoice["amount"]) - money.to_decimal(invoice["reversed_amount"])
    )
    pay_net = money.quantize(payment_net)
    v_ok = (
        voucher["invoice_net"] == inv_net
        and voucher["payment_net"] == pay_net
        and voucher["diff"] == ZERO
    )
    return v_ok and inv_net == pay_net, {
        "invoice_net": inv_net,
        "payment_net": pay_net,
        "voucher_diff": voucher["diff"],
    }
