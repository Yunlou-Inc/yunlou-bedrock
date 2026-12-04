"""商品条码与导入校验纯逻辑单测（CI 必跑）。

验证 TC-2.1.3 条码唯一性/识别、TC-2.1.2 导入校验。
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


barcode_utils = _load(
    "barcode_utils", _ROOT / "addons" / "ylb_product" / "models" / "barcode_utils.py"
)
import_products = _load("import_products", _ROOT / "scripts" / "import_products.py")


def test_barcode_normalize():
    assert barcode_utils.normalize("  6901234567892  ") == "6901234567892"
    assert barcode_utils.normalize(None) == ""


def test_barcode_validate_ok():
    ok, code, err = barcode_utils.validate("6901234567892")
    assert ok and code == "6901234567892" and err == ""


def test_barcode_validate_bad():
    assert barcode_utils.validate("")[0] is False
    assert barcode_utils.validate("abc!!")[0] is False
    assert barcode_utils.validate("1")[0] is False


def test_ean13_check_digit():
    # 690123456789 的校验位应为 2
    assert barcode_utils.ean13_check_digit("690123456789") == "2"
    assert barcode_utils.validate_ean13("6901234567892")[0] is True
    assert barcode_utils.validate_ean13("6901234567893")[0] is False


def test_import_parse_row_valid():
    row = {"品名": "可乐", "条码": "6901234567892", "售价": "3.50", "进价": "2.00"}
    data, errs = import_products.parse_row(row, 2)
    assert not errs
    assert data["售价"] == Decimal("3.50")
    assert data["条码"] == "6901234567892"


def test_import_parse_row_errors():
    # 缺售价 + 非法条码
    row = {"品名": "可乐", "条码": "!!"}
    data, errs = import_products.parse_row(row, 3)
    assert data is None
    assert any("售价" in e for e in errs)


def test_import_duplicate_barcode():
    base = {"品名": "x", "售价": "1.00", "条码": "6901234567892"}
    rows = [base, dict(base)]  # 两条同条码
    valid, errors, dups = import_products.validate_rows(rows)
    assert len(valid) == 1
    assert len(dups) == 1 and "重复条码" in dups[0]
