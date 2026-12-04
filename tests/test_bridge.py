"""硬件桥接纯逻辑单测（CI 必跑）。

验证 TC-3.1.2 小票指令、TC-3.1.3 弹钱箱、TC-3.1.4 扫码防丢字符、TC-3.1.5 失败可见。
"""

import importlib.util
from pathlib import Path

_ROOT = Path(__file__).resolve().parents[1]


def _load(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


# escpos/hardware 用了相对 import（hardware 引 .escpos），需按包方式加载
def _load_package():
    """把 bridge 作为包加载，保证 hardware 的相对 import 生效。"""
    import sys

    sys.path.insert(0, str(_ROOT))
    import bridge.escpos as e  # noqa: E402
    import bridge.hardware as h  # noqa: E402
    return e, h


escpos, hardware = _load_package()
scanner = _load("bridge_scanner", _ROOT / "bridge" / "scanner.py")


def _sample_order():
    return {
        "shop_name": "云楼超市",
        "order_no": "YLB-20260101001",
        "date": "2026-01-01 10:00:00",
        "cashier": "张三",
        "lines": [{"name": "可乐", "qty": 1, "price": 3.5, "subtotal": 3.5}],
        "total": 3.5,
        "paid": 5,
        "change": 1.5,
        "discount": 0,
        "balance": 0,
    }


def test_init_command():
    assert escpos.init() == b"\x1b@"


def test_open_drawer_command():
    """弹钱箱 = ESC p m t1 t2（TC-3.1.3）。"""
    cmd = escpos.open_drawer()
    assert cmd[:2] == b"\x1bp"
    assert cmd[2] == 0  # connector 1
    assert len(cmd) == 5


def test_open_drawer_connector2():
    cmd = escpos.open_drawer(connector=escpos.DRAWER_CONNECTOR_2)
    assert cmd[2] == 1


def test_receipt_contains_key_fields():
    """小票含店名/单号/金额，且中文按 gbk 编码不乱码（TC-3.1.2）。"""
    raw = escpos.build_receipt(_sample_order(), encoding="gbk")
    assert b"\x1b@" in raw  # init
    assert "云楼超市".encode("gbk") in raw
    assert b"YLB-20260101001" in raw
    assert raw.endswith(b"\x1dV\x01")  # 半切结束


def test_receipt_with_drawer_appends_kick():
    raw = escpos.build_receipt_with_drawer(_sample_order(), encoding="gbk")
    assert raw.endswith(escpos.open_drawer())


def test_scanner_decode_fast_and_slow():
    """快扫/慢扫都能识别完整条码（TC-3.1.4）。"""
    decoder = scanner.ScannerDecoder(gap_ms=80)
    # 慢扫：每字符间隔 50ms（< gap）
    slow = [(c, i * 50) for i, c in enumerate("6901234567892")] + [("\r", 700)]
    assert decoder.feed_sequence(slow) == ["6901234567892"]

    decoder2 = scanner.ScannerDecoder(gap_ms=80)
    # 快扫：每字符间隔 5ms
    fast = [(c, i * 5) for i, c in enumerate("6901234567892")] + [("\r", 100)]
    assert decoder2.feed_sequence(fast) == ["6901234567892"]


def test_scanner_gap_discards_partial():
    """间隔超阈值丢弃半截输入，防串码。"""
    decoder = scanner.ScannerDecoder(gap_ms=80)
    items = [("6", 0), ("9", 10), ("0", 200), ("\r", 210)]  # 200-10>80 中断
    assert decoder.feed_sequence(items) == ["0"]


def test_scanner_two_scans():
    """连续两次扫码（TC-3.1.4 连续 20 次的简化）。"""
    decoder = scanner.ScannerDecoder(gap_ms=80)
    items = []
    for code in ("6901234567892", "6901234567893"):
        base = len(items) * 100
        items += [(c, base + i * 5) for i, c in enumerate(code)]
        items.append(("\r", base + 200))
    assert decoder.feed_sequence(items) == ["6901234567892", "6901234567893"]


def test_weight_barcode_parse():
    """标签秤条码解析（生鲜预留，参数可配）。"""
    # 前缀02 + PLU 000123 + 金额 01500 + 校验位 5
    parsed = scanner.parse_weight_barcode("02000123015005")
    assert parsed and parsed["plu"] == "000123"
    assert parsed["value"] == 1500


def test_send_retry_and_failure_visible():
    """TC-3.1.5：失败重试且明确返回，不静默吞掉。"""
    calls = []

    def always_fail(payload):
        calls.append(1)
        return False

    status = hardware.HardwareStatus()
    result = hardware.send_with_retry(always_fail, b"x", max_attempts=3, status=status)
    assert result.ok is False
    assert result.attempts == 3
    assert result.error
    assert status.get("printer") == "offline"


def test_send_success_marks_online():
    status = hardware.HardwareStatus()
    result = hardware.send_with_retry(
        lambda p: True, b"x", status=status, device="drawer"
    )
    assert result.ok is True
    assert status.get("drawer") == "online"
