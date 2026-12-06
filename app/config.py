"""租户级配置：总部统一 define、按门店下发，门店结算时按 tenant_id 取自己的配置。

可复制产品要求"换一家店不用改代码"——促销规则、支付方式、税控、硬件型号
都做成配置项，按店下发。配置来源将来是后台管理界面，现在用 Store 落库，
接口保持不变。

合规路线（用户已确认，写死为约束，不因配置放松）：
    - 支付：必须走持牌聚合网关 provider，严禁资金池、严禁本地伪造成功。
    - 税控：必须走持牌服务商 provider，发票开不出不上线，红冲由服务商兜底。
    - 硬件：型号限定在已确认清单（标签秤/条码秤、网口小票机、HID 扫码枪、
      端口打印钱箱），未确认型号需人工登记后再用。
"""

import json
from pathlib import Path

_ROOT = Path(__file__).resolve().parent

DEFAULT_CONFIG = {
    # 促销规则：按店下发，-full_reduction 满减 / discount_rate 折扣 / member_prices 会员价
    "promo_rules": {
        "full_reduction": {"threshold": "30", "reduce": "3"},
        "discount_rate": None,
        "member_prices": {},
    },
    # 支付方式：本店启用哪些。balance 储值需合规方案签字才开。
    "pay_methods": ["wechat", "cash", "balance"],
    # 支付 provider：持牌聚合网关标识；未绑定 provider 时禁止 wechat 收款。
    "payment_provider": None,
    # 税控 provider：持牌服务商标识；未绑定时发票开不出（结算仍可走，但标记）。
    "fiscal_provider": None,
    # 硬件型号（已确认清单内）。
    "hardware": {
        "scale": "DIGI-5800",       # 寺冈标签秤/条码秤
        "receipt_printer": "EPSON-TM",  # 网口小票机
        "scanner_mode": "HID",       # HID 键盘模拟扫码枪
        "drawer_mode": "port",       # 端口打印钱箱
    },
    # 储值线上通用合规开关（对应 R13）：默认关，需财务签字才开。
    "balance_online_enabled": False,
}


class TenantConfig:
    """按 tenant_id 管理配置。未配置的租户返回 DEFAULT_CONFIG 的副本。"""

    def __init__(self, store):
        self.store = store

    def _table(self):
        with self.store._conn() as c:
            c.execute("""
                CREATE TABLE IF NOT EXISTS tenant_config (
                    tenant_id TEXT PRIMARY KEY,
                    config TEXT NOT NULL,
                    FOREIGN KEY (tenant_id) REFERENCES tenants(tenant_id)
                )
            """)

    def get(self, tenant_id):
        tid = str(tenant_id or "").strip()
        if not tid:
            raise ValueError("tenant_id 不能为空")
        self._table()
        with self.store._conn() as c:
            row = c.execute(
                "SELECT config FROM tenant_config WHERE tenant_id=?", (tid,)
            ).fetchone()
        if row is None:
            return json.loads(json.dumps(DEFAULT_CONFIG))  # 深拷贝，防调用方改脏默认值
        saved = json.loads(row["config"])
        # 与默认深合并：新增字段自动补齐，避免老租户缺字段崩溃
        merged = json.loads(json.dumps(DEFAULT_CONFIG))
        merged.update(saved)
        return merged

    def put(self, tenant_id, patch):
        """局部更新配置（总部下发）。patch 只覆盖出现的键。"""
        tid = str(tenant_id or "").strip()
        if not tid:
            raise ValueError("tenant_id 不能为空")
        self._table()
        current = self.get(tid)
        for k, v in (patch or {}).items():
            if k in DEFAULT_CONFIG:
                if isinstance(DEFAULT_CONFIG[k], dict) and isinstance(v, dict):
                    current[k].update(v)
                else:
                    current[k] = v
        with self.store._conn() as c:
            # 校验租户存在
            self.store._tenant_active(c, tid)
            c.execute(
                "INSERT INTO tenant_config (tenant_id, config) VALUES (?,?) "
                "ON CONFLICT(tenant_id) DO UPDATE SET config=excluded.config",
                (tid, json.dumps(current, ensure_ascii=False)),
            )
        return current

    def promo_rules(self, tenant_id):
        return self.get(tenant_id)["promo_rules"]
