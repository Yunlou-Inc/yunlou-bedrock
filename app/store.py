"""本地持久化：把账本/订单落进 SQLite（零配置、跨平台）。

一笔单结算成功后，checkout 返回的 new_stocks / new_member_* 由本模块在同一事务写入。
幂等键唯一约束兜底：重复订单号在库层再次拦截（防重复提交造成重复扣减）。

默认 SQLite（文件 app_data/ylb.db），也可传 db_path 切换；生产可换 PostgreSQL，
但表结构与 SQL 保持标准，切换成本可控。本模块不依赖 Odoo。
"""

import json
import sqlite3
from decimal import Decimal
from pathlib import Path

_ROOT = Path(__file__).resolve().parent
DEFAULT_DB = _ROOT / "app_data" / "ylb.db"


def _d(value):
    """Decimal → 字符串（金额落库用文本，避免浮点误差）。"""
    if isinstance(value, Decimal):
        return str(value)
    return str(value)


class Store:
    def __init__(self, db_path=None):
        self.db_path = Path(db_path) if db_path else DEFAULT_DB
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._init_schema()

    def _conn(self):
        conn = sqlite3.connect(str(self.db_path))
        conn.row_factory = sqlite3.Row
        return conn

    def _init_schema(self):
        with self._conn() as c:
            c.executescript("""
                CREATE TABLE IF NOT EXISTS products (
                    barcode TEXT PRIMARY KEY,
                    product_id TEXT NOT NULL,
                    name TEXT NOT NULL,
                    price TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS stock_books (
                    product_id TEXT PRIMARY KEY,
                    on_hand TEXT NOT NULL,
                    locked TEXT NOT NULL,
                    txns TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS members (
                    phone TEXT PRIMARY KEY,
                    name TEXT NOT NULL,
                    balance TEXT NOT NULL,
                    txns TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS orders (
                    order_no TEXT PRIMARY KEY,
                    payable TEXT NOT NULL,
                    pay_method TEXT NOT NULL,
                    detail TEXT NOT NULL,
                    created_at TEXT NOT NULL DEFAULT (datetime('now'))
                );
                CREATE TABLE IF NOT EXISTS reconcile_log (
                    order_no TEXT PRIMARY KEY,
                    ok INTEGER NOT NULL,
                    detail TEXT NOT NULL
                );
            """)

    # ---- 初始化种子数据 ---------------------------------------------------
    def seed(self, products, stocks, members):
        """幂等写入种子数据（商品/库存/会员）。已有则不覆盖。"""
        with self._conn() as c:
            for bc, p in products.items():
                c.execute(
                    "INSERT OR IGNORE INTO products VALUES (?,?,?,?)",
                    (bc, p["product_id"], p["name"], _d(p["price"])),
                )
            for pid, b in stocks.items():
                c.execute(
                    "INSERT OR IGNORE INTO stock_books VALUES (?,?,?,?)",
                    (pid, _d(b["on_hand"]), _d(b.get("locked", 0)),
                     json.dumps(b.get("txns", []), ensure_ascii=False, default=str)),
                )
            for phone, m in members.items():
                c.execute(
                    "INSERT OR IGNORE INTO members VALUES (?,?,?,?)",
                    (phone, m.get("name", ""), _d(m["balance"]),
                     json.dumps(m.get("txns", []), ensure_ascii=False, default=str)),
                )

    # ---- 读取账本（喂给 checkout 判据）------------------------------------
    def load_state(self):
        """返回 checkout 需要的 {products, stocks, members}（金额已转 Decimal）。"""
        with self._conn() as c:
            products = {}
            for r in c.execute("SELECT * FROM products"):
                products[r["barcode"]] = {
                    "product_id": r["product_id"], "name": r["name"],
                    "price": Decimal(r["price"]),
                }
            stocks = {}
            for r in c.execute("SELECT * FROM stock_books"):
                stocks[r["product_id"]] = {
                    "on_hand": Decimal(r["on_hand"]),
                    "locked": Decimal(r["locked"]),
                    "txns": json.loads(r["txns"]),
                }
            members = {}
            for r in c.execute("SELECT * FROM members"):
                members[r["phone"]] = {
                    "name": r["name"], "balance": Decimal(r["balance"]),
                    "txns": json.loads(r["txns"]),
                }
        return {"products": products, "stocks": stocks, "members": members}

    # ---- 提交一笔结算（单事务，幂等兜底）----------------------------------
    def commit(self, result):
        """把 checkout 结果落库：订单 + 库存新值 + 会员新值 + 对账日志。

        同一事务完成，任一失败整体回滚；订单号主键冲突即视为重复单，拒绝。
        """
        if not result.get("ok"):
            raise ValueError("对账不平的结果禁止落库")
        with self._conn() as c:
            c.execute("BEGIN IMMEDIATE")
            try:
                c.execute(
                    "INSERT INTO orders (order_no, payable, pay_method, detail) VALUES (?,?,?,?)",
                    (result["order_no"], result["payable"], result["pay_method"],
                     json.dumps(result, ensure_ascii=False, default=str)),
                )
                for pid, b in result["new_stocks"].items():
                    c.execute(
                        "UPDATE stock_books SET on_hand=?, txns=? WHERE product_id=?",
                        (_d(b["on_hand"]),
                         json.dumps(b["txns"], ensure_ascii=False, default=str), pid),
                    )
                if result.get("new_member_phone"):
                    c.execute(
                        "UPDATE members SET balance=?, txns=? WHERE phone=?",
                        (_d(result["new_member_balance"]),
                         json.dumps(result["new_member_txns"], ensure_ascii=False, default=str),
                         result["new_member_phone"]),
                    )
                c.execute(
                    "INSERT INTO reconcile_log (order_no, ok, detail) VALUES (?,?,?)",
                    (result["order_no"], 1 if result["reconcile"]["ok"] else 0,
                     json.dumps(result["reconcile"], ensure_ascii=False)),
                )
            except sqlite3.IntegrityError as exc:
                raise ValueError("订单已存在（幂等拦截）：%s" % exc)
            c.commit()

    # ---- 查询（给 Web POS 展示）-------------------------------------------
    def list_orders(self, limit=20):
        with self._conn() as c:
            rows = c.execute(
                "SELECT order_no, payable, pay_method, created_at FROM orders "
                "ORDER BY rowid DESC LIMIT ?", (limit,)
            ).fetchall()
        return [dict(r) for r in rows]

    def get_order(self, order_no):
        with self._conn() as c:
            row = c.execute("SELECT detail FROM orders WHERE order_no=?", (order_no,)).fetchone()
        return json.loads(row["detail"]) if row else None

    def snapshot(self):
        """当前账本快照（给页面展示库存/余额）。"""
        state = self.load_state()
        stocks = {
            pid: {"on_hand": _d(b["on_hand"]), "available": _d(
                b["on_hand"] - b["locked"])}
            for pid, b in state["stocks"].items()
        }
        members = {
            phone: {"name": m["name"], "balance": _d(m["balance"])}
            for phone, m in state["members"].items()
        }
        products = [
            {"barcode": bc, "name": p["name"], "price": _d(p["price"])}
            for bc, p in state["products"].items()
        ]
        return {"products": products, "stocks": stocks, "members": members}
