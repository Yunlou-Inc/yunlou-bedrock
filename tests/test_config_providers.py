"""租户配置 + 合规 provider 边界单测。"""

import importlib.util
import tempfile
from decimal import Decimal
from pathlib import Path

_ROOT = Path(__file__).resolve().parents[1]


def _load(name, rel):
    spec = importlib.util.spec_from_file_location(name, _ROOT / rel)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


st_mod = _load("st_cfg_test", "app/store.py")
cfg_mod = _load("cfg_test", "app/config.py")
prov_mod = _load("prov_test", "app/providers.py")


def _store(td):
    s = st_mod.Store(str(Path(td) / "t.db"))
    s.register_tenant("T1", "一号店")
    s.register_tenant("T2", "二号店")
    return s


# ---- 租户配置 -------------------------------------------------------------

def test_default_config_isolated_copy():
    """默认配置是深拷贝，改一个租户不会污染另一个。"""
    with tempfile.TemporaryDirectory() as td:
        cfg = cfg_mod.TenantConfig(_store(td))
        a = cfg.get("T1")
        a["promo_rules"]["full_reduction"]["reduce"] = "99"
        b = cfg.get("T2")
        assert b["promo_rules"]["full_reduction"]["reduce"] == "3"


def test_config_per_tenant_override():
    """总部可按店下发不同促销规则。"""
    with tempfile.TemporaryDirectory() as td:
        cfg = cfg_mod.TenantConfig(_store(td))
        cfg.put("T1", {"promo_rules": {"full_reduction": {"threshold": "50", "reduce": "10"}}})
        assert cfg.promo_rules("T1")["full_reduction"]["threshold"] == "50"
        assert cfg.promo_rules("T2")["full_reduction"]["threshold"] == "30"


def test_config_rejects_empty_tenant():
    with tempfile.TemporaryDirectory() as td:
        cfg = cfg_mod.TenantConfig(_store(td))
        for fn in (lambda: cfg.get(""), lambda: cfg.put(None, {})):
            try:
                fn()
            except ValueError as exc:
                assert "tenant" in str(exc)
            else:
                assert False


# ---- provider 边界：未配置明确拒绝 ----------------------------------------

def test_missing_provider_raises():
    """未绑定 provider → 明确拒绝，绝不伪造成功。"""
    reg = prov_mod.ProviderRegistry()
    for kind in ("payment", "fiscal", "hardware"):
        try:
            reg.get(kind, "T1")
        except prov_mod.ProviderNotConfigured as exc:
            assert kind in str(exc)
        else:
            assert False, "%s 未配置却未拒绝" % kind


def test_registered_provider_returned():
    reg = prov_mod.ProviderRegistry()
    hw = prov_mod.NoopHardwareProvider()
    reg.register("hardware", "T1", hw)
    assert reg.get("hardware", "T1") is hw
    assert reg.configured("hardware", "T1") is True
    assert reg.configured("hardware", "T2") is False
    try:
        reg.get("hardware", "T2")
    except prov_mod.ProviderNotConfigured:
        pass
    else:
        assert False, "跨租户取到别人的 provider"


def test_provider_contracts_not_implemented():
    """契约基类默认抛 NotImplementedError——不接真 SDK 就不会假成功。"""
    for Contract in (prov_mod.PaymentProviderContract, prov_mod.FiscalProviderContract):
        obj = Contract()
        method = "create_payment" if Contract is prov_mod.PaymentProviderContract else "issue"
        args = ("T1", "SO1", Decimal("1.00"), {}) if method == "issue" else ("T1", "SO1", Decimal("1.00"))
        try:
            getattr(obj, method)(*args)
        except NotImplementedError:
            pass
        else:
            assert False, "契约基类竟有实现"


def test_noop_hardware_logs_calls():
    """演示 provider 记录调用，用于端到端验证硬件边界被调用。"""
    hw = prov_mod.NoopHardwareProvider()
    assert hw.print_receipt("T1", b"\x1b@") is True
    assert hw.open_drawer("T1") is True
    assert hw.push_plu("T1", [{"plu": "1"}])["count"] == 1
    assert [c[0] for c in hw.calls] == ["print_receipt", "open_drawer", "push_plu"]


def test_invalid_provider_kind_rejected():
    reg = prov_mod.ProviderRegistry()
    try:
        reg.register("money_pool", "T1", object())
    except ValueError as exc:
        assert "未知" in str(exc)
    else:
        assert False
