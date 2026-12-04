"""HID 扫码枪输入处理：纯逻辑，不依赖 Odoo/键盘驱动，可在 CI 中单测。

依据 15-P3施工卡 TC-3.1.4：扫码枪作为键盘输入（USB HID），加购不丢字符。
验收：连续扫 20 次条码完整识别，快扫慢扫都正确。

设计要点：
    - HID 扫码枪本质是"高速键盘输入 + 回车结尾"。逐字符到达，需缓冲。
    - 用"字符间隔时间"判断一次扫码的边界：间隔超过 GAP_MS 视为新一次输入。
    - 回车（\r / \n）为结束符，触发一次完整条码输出。
    - 防丢字符：缓冲不被并发清空，只在结束时整体交付并重置。
"""

# 两次按键间隔超过该值（毫秒）视为新一次扫码（快扫/慢扫都能覆盖）
DEFAULT_GAP_MS = 80
# 合法条码结束键
END_KEYS = ("\r", "\n")


class ScannerDecoder:
    """把逐字符的 HID 键盘事件解码成完整条码。

    用法：
        decoder = ScannerDecoder()
        result = decoder.feed("6", ts=1000)   # None（还在缓冲）
        ...
        result = decoder.feed("\r", ts=1150)  # "6901234567892"（触发交付）
    """

    def __init__(self, gap_ms=DEFAULT_GAP_MS):
        self.gap_ms = gap_ms
        self._buffer = []
        self._last_ts = None

    def feed(self, ch, ts):
        """喂入一个字符与其时间戳（毫秒）。

        Returns:
            str 或 None：扫码完成时返回完整条码，否则 None。
        """
        # 结束符优先：回车是扫码枪主动结束信号，不受字符间隔影响
        # （扫码枪发完末字符到回车之间可能稍长，若按中断处理会丢整码）
        if ch in END_KEYS:
            if not self._buffer:
                self._last_ts = ts
                return None
            code = "".join(self._buffer)
            self._buffer = []
            self._last_ts = ts
            return code

        # 普通字符：间隔超时且已有缓冲 → 视为一次中断，丢弃半截输入（防串码）
        if self._last_ts is not None and (ts - self._last_ts) > self.gap_ms:
            if self._buffer:
                self._buffer = []
        self._last_ts = ts

        # 只接受可见单字符（过滤修饰键上报）
        if len(ch) == 1 and ch.isprintable():
            self._buffer.append(ch)
        return None

    def feed_sequence(self, items):
        """批量喂入 [(char, ts), ...]，返回识别出的条码列表。"""
        out = []
        for ch, ts in items:
            code = self.feed(ch, ts)
            if code:
                out.append(code)
        return out

    def reset(self):
        """清空缓冲（如 POS 切页/取消收款时）。"""
        self._buffer = []
        self._last_ts = None


def is_weight_barcode(code, prefixes=("01", "02", "2")):
    """粗判是否为称重标签码（标签秤方案，见 07-硬件适配方案 1.2）。

    注意：具体前缀/格式必须到店用真实标签样本验证，这里只做可配置的粗判，
    不写死格式——正是图纸强调的"没有样本解析器写不出来"的纪律体现。
    """
    s = str(code or "").strip()
    return any(s.startswith(p) for p in prefixes)


def parse_weight_barcode(code, prefix_len=2, plu_len=6, value_len=5,
                         value_unit="cent", prefixes=("01", "02")):
    """解析标签秤条码（生鲜预留，P6 用；P3 先把解析骨架落地）。

    常见格式：前缀 + PLU码 + 重量/金额 + 校验位。格式因秤而异，全部参数可配，
    现场拿到真实样本后调参即可，不改代码结构（07 号 1.2 纪律）。

    Args:
        code: 原始条码字符串。
        prefix_len/plu_len/value_len: 各段长度（按样本配）。
        value_unit: "cent" 表示金额按分、"gram" 表示重量按克。
        prefixes: 识别为称重码的前缀集合。

    Returns:
        dict 或 None：{plu, value, value_unit, raw}；解析失败返回 None。
    """
    s = str(code or "").strip()
    if not any(s.startswith(p) for p in prefixes):
        return None
    expected_len = prefix_len + plu_len + value_len + 1  # +1 校验位
    if len(s) != expected_len or not s.isdigit():
        return None
    plu = s[prefix_len:prefix_len + plu_len]
    value_raw = s[prefix_len + plu_len:prefix_len + plu_len + value_len]
    # 校验位算法因秤而异，这里只做"存在校验位"的结构校验，不自行判定正确性
    # （现场样本确定算法后在 P6 补 verify_check_digit）
    return {
        "plu": plu,
        "value": int(value_raw),
        "value_unit": value_unit,
        "raw": s,
    }
