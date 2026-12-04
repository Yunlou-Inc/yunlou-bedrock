"""P6 WP-6.1 生鲜条码解析单测（CI 必跑）。

验证：校验位不可靠就报错不静默、样本回放准确率 100%、PLU 下发诚实回执。
依据 18-P6施工卡：没有真实样本解析器不动工——本测试用固定样本模拟现场采集。
"""

import importlib.util
from decimal import Decimal
from pathlib import Path

_ROOT = Path(__file__).resolve().parents[1]


def _load(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


s = _load("scale_parser", _ROOT / "addons" / "ylb_scale" / "models" / "scale_parser.py")

# 校验位已按 EAN-13 算法算好的样本（前缀01 + PLU 000123 + 金额分 + 校验位）
CODE_500 = "01000123005008"  # PLU 000123, 500 分 = 5.00 元
CODE_800 = "01000123008005"  # PLU 000123, 800 分 = 8.00 元


def test_parse_amount_label():
    """解析金额标签：PLU + 金额（分→元）。"""
    r = s.parse_label(CODE_500, verify_check=True)
    assert r["plu"] == "000123"
    assert r["amount"] == Decimal("5.00")
    assert r["value_unit"] == "cent"


def test_wrong_check_digit_rejected():
    """校验位错误 → 明确报错，绝不静默放行（硬停止点精神）。"""
    bad = CODE_500[:-1] + "9"  # 末位改错
    try:
        s.parse_label(bad, verify_check=True)
        assert False, "校验位错误应拒绝"
    except ValueError as e:
        assert "校验位错误" in str(e)


def test_non_weight_barcode_rejected():
    """非称重码前缀 → 明确拒绝。"""
    try:
        s.parse_label("6901234567892")
        assert False, "非称重码应拒绝"
    except ValueError as e:
        assert "非称重标签码" in str(e)


def test_bad_format_rejected():
    """格式不符（位数/非数字）→ 明确拒绝。"""
    try:
        s.parse_label("01ABCDE12345")
        assert False, "格式不符应拒绝"
    except ValueError:
        pass


def test_weight_label():
    """重量标签：克→千克。"""
    fmt = s.ScaleFormat(prefixes=("02",), value_kind="weight", check_digit="none")
    fmt.check_digit = "none"  # 跳过校验以便专注单位换算
    r = s.parse_label("02000456012347", fmt=fmt, verify_check=False)
    assert r["plu"] == "000456"
    assert r["weight"] == Decimal("1.234")
    assert r["value_unit"] == "gram"


def test_replay_samples_all_pass():
    """真实样本回放准确率 100% → 解析器可用。"""
    samples = [
        {"raw": CODE_500, "plu": "000123", "amount": "5.00"},
        {"raw": CODE_800, "plu": "000123", "amount": "8.00"},
    ]
    r = s.replay_samples(samples, verify_check=True)
    assert r["ok"] is True and r["passed"] == 2


def test_replay_samples_detect_failure():
    """样本回放有不符 → 明确列出失败项，不掩盖。"""
    samples = [
        {"raw": CODE_500, "plu": "000123", "amount": "9.99"},  # 标注错
    ]
    r = s.replay_samples(samples, verify_check=True)
    assert r["ok"] is False
    assert r["failures"][0]["raw"] == CODE_500


def test_build_plu_payload():
    """PLU 下发载荷字段确定、金额量化。"""
    p = s.build_plu_payload({"plu": "001", "name": "苹果", "unit_price": "5.999"})
    assert p["unit_price"] == Decimal("6.00")
    assert p["op"] == "upsert"


def test_plu_payload_rejects_bad_price():
    """单价非正 → 拒绝下发（不传脏数据到秤）。"""
    try:
        s.build_plu_payload({"plu": "001", "name": "苹果", "unit_price": "0"})
        assert False, "单价为 0 应拒绝"
    except ValueError:
        pass


def test_plu_result_no_fake_success():
    """无回执/失败 → 标 failed，不假装成功。"""
    payload = s.build_plu_payload({"plu": "001", "name": "苹果", "unit_price": "5.00"})
    r = s.apply_plu_result(payload, {"ok": False, "error": "秤离线"})
    assert r["status"] == "failed" and "秤离线" in r["error"]
    r2 = s.apply_plu_result(payload, {"ok": True})
    assert r2["status"] == "done"
