"""多店调拨纯逻辑（P6 WP-6.3，依据 18-P6施工卡）。

起点：单店已稳定、财务对平且有明确扩张。库存是商超命门，调拨不得搞乱账。

铁律（TC-6.3.2 / 停止点 3）：
    1. 调拨闭环：一店出库（减）、一店入库（增）、在途归零，流水完整可查。
    2. 库存对账：各店账面 = 流水累计，差异为 0 才可对平。
    3. 权限隔离：店长只看本店，总部可跨店（由 Odoo 记录规则落地，本模块给判定）。
数量用 Decimal，复用 ylb_inventory.ledger 的记账思想（每次变动写流水）。
"""

import sys
from pathlib import Path

_MONEY_DIR = Path(__file__).resolve().parents[2] / "ylb_base" / "models"
if str(_MONEY_DIR) not in sys.path:
    sys.path.insert(0, str(_MONEY_DIR))
import money  # noqa: E402

ZERO = money.ZERO


def to_qty(value):
    return money.to_decimal(value)


class TransferLedger:
    """调拨台账：管理各店库存 + 在途 + 流水。

    库位约定：source（调出店）、transit（在途）、dest（调入店）。
    一次调拨：source 减 qty → transit 加 qty → transit 减 qty → dest 加 qty。
    """

    def __init__(self, stock=None, transit=None):
        self.stock = {k: to_qty(v) for k, v in (stock or {}).items()}
        self.transit = {k: to_qty(v) for k, v in (transit or {}).items()}
        self.txns = []

    def _ensure(self, loc):
        self.stock.setdefault(loc, ZERO)
        self.transit.setdefault(loc, ZERO)

    def ship(self, product, qty, source, dest, ref=""):
        """调拨出库：source 库存减，dest 在途加（在途挂在调入店名下）。"""
        qty = to_qty(qty)
        if qty <= ZERO:
            raise ValueError("调拨量必须大于 0")
        self._ensure(source)
        self._ensure(dest)
        if self.stock[source] < qty:
            raise ValueError("调出店库存不足：%s 仅有 %s，需 %s"
                             % (source, self.stock[source], qty))
        self.stock[source] = money.quantize(self.stock[source] - qty)
        self.transit[dest] = money.quantize(self.transit[dest] + qty)
        self.txns.append({
            "type": "ship", "product": product, "qty": qty,
            "source": source, "dest": dest, "ref": ref,
            "stock_after_source": self.stock[source],
            "transit_after_dest": self.transit[dest],
        })

    def receive(self, product, qty, dest, ref=""):
        """调拨入库：dest 在途减、库存加。"""
        qty = to_qty(qty)
        if qty <= ZERO:
            raise ValueError("入库量必须大于 0")
        self._ensure(dest)
        if self.transit[dest] < qty:
            raise ValueError("在途不足：%s 在途仅 %s，需 %s"
                             % (dest, self.transit[dest], qty))
        self.transit[dest] = money.quantize(self.transit[dest] - qty)
        self.stock[dest] = money.quantize(self.stock[dest] + qty)
        self.txns.append({
            "type": "receive", "product": product, "qty": qty,
            "dest": dest, "ref": ref,
            "stock_after_dest": self.stock[dest],
            "transit_after_dest": self.transit[dest],
        })

    def full_transfer(self, product, qty, source, dest, ref=""):
        """完整调拨一单：出库 + 入库一步到位（在途瞬时闭环，供快速验收）。"""
        self.ship(product, qty, source, dest, ref=ref)
        self.receive(product, qty, dest, ref=ref)

    def transit_total(self):
        """在途合计（应能归零）。"""
        return money.add(*self.transit.values()) if self.transit else ZERO

    def verify_stock(self, product_txns, initial_stock):
        """各店库存对账：initial + 净变动（本店入-出）应等于账面（差异为 0）。

        product_txns: 与本店相关的出入库流水（ship 出为负，receive 入为正）。
        initial_stock: {店: 期初库存}。
        """
        expected = {loc: to_qty(v) for loc, v in initial_stock.items()}
        for t in product_txns:
            loc = t.get("dest") if t["type"] == "receive" else t.get("source")
            delta = to_qty(t["qty"]) if t["type"] == "receive" else -to_qty(t["qty"])
            expected.setdefault(loc, ZERO)
            expected[loc] = money.quantize(expected[loc] + delta)
        diffs = {}
        for loc in set(expected) | set(self.stock):
            exp = expected.get(loc, ZERO)
            act = self.stock.get(loc, ZERO)
            diffs[loc] = money.quantize(act - exp)
        ok = all(d == ZERO for d in diffs.values())
        return {"ok": ok, "diffs": diffs}


def can_view(store_of_user, target_store, role):
    """数据隔离判定：店长只看本店，总部可跨店（TC-6.3.1）。"""
    if role == "总部":
        return True
    if role == "店长":
        return store_of_user == target_store
    return False


def m6c_gate(stock_ok, transit_zero, txn_complete):
    """M6C 门禁：库存对账差异为 0 + 在途清零 + 流水闭环，才可上线调拨。"""
    checks = {
        "stock_zero_diff": bool(stock_ok),
        "transit_zero": to_qty(transit_zero) == ZERO,
        "txn_complete": bool(txn_complete),
    }
    return {"ok": all(checks.values()), "checks": checks}
