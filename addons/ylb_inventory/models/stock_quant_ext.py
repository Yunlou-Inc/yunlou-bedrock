"""库存扩展 + 服务端权威扣减封装。

复用 Odoo 原生 stock.quant 作为唯一库存真相（TC-2.3.1，不自建库存账）：
    - 在库量、锁定量都落在 stock.quant（锁定字段为商城预留，见 11 号 5.2）
    - 扣减用 SELECT ... FOR UPDATE 行锁串行化，防超卖（24 号并发思路）
    - 每次变动写 ylb.stock.txn 流水，供对账

注意：无幂等键的流水（入库/盘点/锁/释放）idempotency_key 留 NULL，
PostgreSQL UNIQUE 约束允许多个 NULL，不会误伤；空串 '' 则会冲突。
"""

from odoo import api, fields, models

from . import ledger


class StockQuant(models.Model):
    _inherit = "stock.quant"

    # 商城预留字段（11 号 5.2）：线上下单先锁，支付转正式扣减
    ylb_locked_qty = fields.Float(string="锁定库存", default=0.0)
    ylb_lock_expire_at = fields.Datetime(string="锁过期时间（TTL）")

    def _write_txn(self, product, location, txn):
        vals = {
            "product_id": product.id,
            "location_id": location.id,
            "type": txn["type"],
            "qty": txn.get("qty", 0.0),
            "locked_delta": txn.get("locked_delta", 0.0),
            "on_hand_after": txn.get("on_hand_after", 0.0),
            "ref": txn.get("ref", ""),
        }
        key = txn.get("idempotency_key")
        if key:  # 仅在有键时写，无键留 NULL
            vals["idempotency_key"] = key
        self.env["ylb.stock.txn"].sudo().create(vals)

    def deduct_stock(self, product, qty, idempotency_key, location=None, ref=""):
        """权威扣减（幂等、防超卖），返回 (扣后在库, 是否复用)。

        并发：对该商品+库位的 quant 行加 FOR UPDATE 锁。
        """
        location = location or self.env.ref("stock.stock_location_stock")
        quant = self.sudo().search(
            [("product_id", "=", product.id), ("location_id", "=", location.id)],
            limit=1,
        )
        on_hand = quant.quantity if quant else 0.0
        locked = quant.ylb_locked_qty if quant else 0.0
        # 幂等判重（数据库唯一约束是最后防线）
        existing = self.env["ylb.stock.txn"].sudo().search(
            [("idempotency_key", "=", idempotency_key)], limit=1
        )
        if existing:
            return on_hand, True

        # FOR UPDATE 行锁：锁住 quant 行，串行化同商品扣减
        if quant:
            self.env.cr.execute(
                "SELECT id FROM stock_quant WHERE id = %s FOR UPDATE", (quant.id,)
            )
        txns = []  # 单次扣减，无历史流水参与计算（on_hand 已是权威当前值）
        new_on_hand, new_txns, _reused = ledger.deduct(
            on_hand, locked, txns, qty, idempotency_key, ref
        )
        if quant:
            quant.sudo().write({"quantity": new_on_hand})
        else:
            self.sudo().create(
                {
                    "product_id": product.id,
                    "location_id": location.id,
                    "quantity": new_on_hand,
                }
            )
        self._write_txn(product, location, new_txns[-1])
        return new_on_hand, False

    def receive_stock(self, product, qty, location=None, ref=""):
        """采购入库：增加 stock.quant 并写流水。"""
        location = location or self.env.ref("stock.stock_location_stock")
        quant = self.sudo().search(
            [("product_id", "=", product.id), ("location_id", "=", location.id)],
            limit=1,
        )
        on_hand = quant.quantity if quant else 0.0
        new_on_hand, txn = ledger.receive(on_hand, qty, ref)
        if quant:
            quant.sudo().write({"quantity": new_on_hand})
        else:
            self.sudo().create(
                {
                    "product_id": product.id,
                    "location_id": location.id,
                    "quantity": new_on_hand,
                }
            )
        self._write_txn(product, location, txn)
        return new_on_hand

    @api.model
    def verify_stock_reconcile(self, product, location=None):
        """库存对账（硬门禁）：stock.quant vs 流水累计，返回 (是否对平, 差异)。

        以首次入库前的 0 为基准，累计所有 receive/deduct/adjust 的 qty。
        """
        location = location or self.env.ref("stock.stock_location_stock")
        quant = self.sudo().search(
            [("product_id", "=", product.id), ("location_id", "=", location.id)],
            limit=1,
        )
        actual = quant.quantity if quant else 0.0
        txns = self.env["ylb.stock.txn"].sudo().search(
            [("product_id", "=", product.id), ("location_id", "=", location.id)],
            order="id asc",
        )
        raw = [{"qty": t.qty, "type": t.type} for t in txns]
        expected = ledger.reconcile(0, raw)
        return ledger.verify_reconcile(actual, expected)
