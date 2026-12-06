"""多租户持久化内核：把账本/订单按租户（门店）隔离落进 SQLite。

可复制产品的定义性特征 = 一套部署服务多家店、数据严格隔离。
本模块所有读写都强制 tenant_id：
    - 缺 tenant_id → 直接拒绝（fail closed），绝不返回"全部租户"的数据。
    - 每张业务表以 (tenant_id, 业务主键) 为复合主键，物理隔离。
    - 租户注册表 tenants 独立；未注册租户禁止写入。

默认 SQLite（文件 app_data/ylb.db），零配置、跨平台。表结构与 SQL 保持标准，
生产可切 PostgreSQL（只需替换连接层）。金额落库用文本，避免浮点误差。
本模块不依赖 Odoo。
"""

import json
import sqlite3
from decimal import Decimal
from pathlib import Path

# 数据库统一放仓库根目录 app_data/（已被 .gitignore 忽略，营业数据禁止入库）
_ROOT = Path(__file__).resolve().parents[1]
DEFAULT_DB = _ROOT / "app_data" / "ylb.db"


def _d(value):
    """Decimal → 字符串（金额落库用文本，避免浮点误差）。"""
    return str(value)


def _require_tenant(tenant_id):
    """fail closed：任何为空的租户号都拒绝。"""
    tid = str(tenant_id or "").strip()
    if not tid:
        raise ValueError("tenant_id 不能为空（禁止跨租户裸查询）")
    return tid


class Store:
    def __init__(self, db_path=None):
        self.db_path = Path(db_path) if db_path else DEFAULT_DB
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._init_schema()

    def _conn(self):
        conn = sqlite3.connect(str(self.db_path))
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA foreign_keys=ON")
        return conn

    def _init_schema(self):
        with self._conn() as c:
            c.executescript("""
                CREATE TABLE IF NOT EXISTS tenants (
                    tenant_id TEXT PRIMARY KEY,
                    name TEXT NOT NULL,
                    active INTEGER NOT NULL DEFAULT 1,
                    created_at TEXT NOT NULL DEFAULT (datetime('now'))
                );
                CREATE TABLE IF NOT EXISTS products (
                    tenant_id TEXT NOT NULL,
                    barcode TEXT NOT NULL,
                    product_id TEXT NOT NULL,
                    name TEXT NOT NULL,
                    price TEXT NOT NULL,
                    PRIMARY KEY (tenant_id, barcode),
                    FOREIGN KEY (tenant_id) REFERENCES tenants(tenant_id)
                );
                CREATE TABLE IF NOT EXISTS stock_books (
                    tenant_id TEXT NOT NULL,
                    product_id TEXT NOT NULL,
                    on_hand TEXT NOT NULL,
                    locked TEXT NOT NULL,
                    txns TEXT NOT NULL,
                    PRIMARY KEY (tenant_id, product_id),
                    FOREIGN KEY (tenant_id) REFERENCES tenants(tenant_id)
                );
                CREATE TABLE IF NOT EXISTS members (
                    tenant_id TEXT NOT NULL,
                    phone TEXT NOT NULL,
                    name TEXT NOT NULL,
                    balance TEXT NOT NULL,
                    txns TEXT NOT NULL,
                    PRIMARY KEY (tenant_id, phone),
                    FOREIGN KEY (tenant_id) REFERENCES tenants(tenant_id)
                );
                CREATE TABLE IF NOT EXISTS orders (
                    tenant_id TEXT NOT NULL,
                    order_no TEXT NOT NULL,
                    payable TEXT NOT NULL,
                    pay_method TEXT NOT NULL,
                    detail TEXT NOT NULL,
                    created_at TEXT NOT NULL DEFAULT (datetime('now')),
                    PRIMARY KEY (tenant_id, order_no),
                    FOREIGN KEY (tenant_id) REFERENCES tenants(tenant_id)
                );
                CREATE TABLE IF NOT EXISTS reconcile_log (
                    tenant_id TEXT NOT NULL,
                    order_no TEXT NOT NULL,
                    ok INTEGER NOT NULL,
                    detail TEXT NOT NULL,
                    PRIMARY KEY (tenant_id, order_no),
                    FOREIGN KEY (tenant_id) REFERENCES tenants(tenant_id)
                );
            """)

    # ---- 租户注册 ---------------------------------------------------------
    def register_tenant(self, tenant_id, name, active=True):
        """注册门店（幂等）。未注册的租户无法写入任何业务表。"""
        tid = _require_tenant(tenant_id)
        with self._conn() as c:
            c.execute(
                "INSERT OR IGNORE INTO tenants (tenant_id, name, active) VALUES (?,?,?)",
                (tid, name, 1 if active else 0),
            )

    def list_tenants(self):
        with self._conn() as c:
            return [
                {"tenant_id": r["tenant_id"], "name": r["name"], "active": bool(r["active"])}
                for r in c.execute("SELECT tenant_id, name, active FROM tenants ORDER BY tenant_id")
            ]

    def _tenant_active(self, c, tid):
        row = c.execute("SELECT active FROM tenants WHERE tenant_id=?", (tid,)).fetchone()
        if row is None:
            raise ValueError("租户未注册：%s" % tid)
        if not row["active"]:
            raise ValueError("租户已停用：%s" % tid)

    # ---- 种子数据（按租户）-------------------------------------------------
    def seed(self, tenant_id, products, stocks, members):
        """幂等写入某租户的种子数据。已有则不覆盖。"""
        tid = _require_tenant(tenant_id)
        with self._conn() as c:
            self._tenant_active(c, tid)
            for bc, p in products.items():
                c.execute(
                    "INSERT OR IGNORE INTO products (tenant_id,barcode,product_id,name,price) "
                    "VALUES (?,?,?,?,?)",
                    (tid, bc, p["product_id"], p["name"], _d(p["price"])),
                )
            for pid, b in stocks.items():
                c.execute(
                    "INSERT OR IGNORE INTO stock_books "
                    "(tenant_id,product_id,on_hand,locked,txns) VALUES (?,?,?,?,?)",
                    (tid, pid, _d(b["on_hand"]), _d(b.get("locked", 0)),
                     json.dumps(b.get("txns", []), ensure_ascii=False, default=str)),
                )
            for phone, m in members.items():
                c.execute(
                    "INSERT OR IGNORE INTO members "
                    "(tenant_id,phone,name,balance,txns) VALUES (?,?,?,?,?)",
                    (tid, phone, m.get("name", ""), _d(m["balance"]),
                     json.dumps(m.get("txns", []), ensure_ascii=False, default=str)),
                )

    # ---- 读取账本（仅本租户，喂给 checkout 判据）--------------------------
    def load_state(self, tenant_id):
        """返回该租户的 {products, stocks, members}（金额已转 Decimal）。"""
        tid = _require_tenant(tenant_id)
        with self._conn() as c:
            self._tenant_active(c, tid)
            products = {}
            for r in c.execute(
                "SELECT barcode,product_id,name,price FROM products WHERE tenant_id=?", (tid,)
            ):
                products[r["barcode"]] = {
                    "product_id": r["product_id"], "name": r["name"],
                    "price": Decimal(r["price"]),
                }
            stocks = {}
            for r in c.execute(
                "SELECT product_id,on_hand,locked,txns FROM stock_books WHERE tenant_id=?", (tid,)
            ):
                stocks[r["product_id"]] = {
                    "on_hand": Decimal(r["on_hand"]), "locked": Decimal(r["locked"]),
                    "txns": json.loads(r["txns"]),
                }
            members = {}
            for r in c.execute(
                "SELECT phone,name,balance,txns FROM members WHERE tenant_id=?", (tid,)
            ):
                members[r["phone"]] = {
                    "name": r["name"], "balance": Decimal(r["balance"]),
                    "txns": json.loads(r["txns"]),
                }
        return {"products": products, "stocks": stocks, "members": members}

    # ---- 提交一笔结算（单事务，幂等兜底，租户隔离）------------------------
    def commit(self, tenant_id, result):
        """把 checkout 结果落库：订单 + 库存新值 + 会员新值 + 对账日志。

        同一事务完成，任一失败整体回滚；同租户订单号主键冲突即视为重复单。
        """
        tid = _require_tenant(tenant_id)
        if not result.get("ok"):
            raise ValueError("对账不平的结果禁止落库")
        with self._conn() as c:
            c.execute("BEGIN IMMEDIATE")
            try:
                self._tenant_active(c, tid)
                c.execute(
                    "INSERT INTO orders (tenant_id,order_no,payable,pay_method,detail) "
                    "VALUES (?,?,?,?,?)",
                    (tid, result["order_no"], result["payable"], result["pay_method"],
                     json.dumps(result, ensure_ascii=False, default=str)),
                )
                for pid, b in result["new_stocks"].items():
                    c.execute(
                        "UPDATE stock_books SET on_hand=?, txns=? "
                        "WHERE tenant_id=? AND product_id=?",
                        (_d(b["on_hand"]),
                         json.dumps(b["txns"], ensure_ascii=False, default=str), tid, pid),
                    )
                if result.get("new_member_phone"):
                    c.execute(
                        "UPDATE members SET balance=?, txns=? WHERE tenant_id=? AND phone=?",
                        (_d(result["new_member_balance"]),
                         json.dumps(result["new_member_txns"], ensure_ascii=False, default=str),
                         tid, result["new_member_phone"]),
                    )
                c.execute(
                    "INSERT INTO reconcile_log (tenant_id,order_no,ok,detail) VALUES (?,?,?,?)",
                    (tid, result["order_no"], 1 if result["reconcile"]["ok"] else 0,
                     json.dumps(result["reconcile"], ensure_ascii=False)),
                )
            except sqlite3.IntegrityError as exc:
                raise ValueError("订单已存在（幂等拦截）：%s" % exc)
            c.commit()

    # ---- 查询（仅本租户）---------------------------------------------------
    def list_orders(self, tenant_id, limit=20):
        tid = _require_tenant(tenant_id)
        with self._conn() as c:
            rows = c.execute(
                "SELECT order_no, payable, pay_method, created_at FROM orders "
                "WHERE tenant_id=? ORDER BY rowid DESC LIMIT ?", (tid, limit)
            ).fetchall()
        return [dict(r) for r in rows]

    def get_order(self, tenant_id, order_no):
        tid = _require_tenant(tenant_id)
        with self._conn() as c:
            row = c.execute(
                "SELECT detail FROM orders WHERE tenant_id=? AND order_no=?", (tid, order_no)
            ).fetchone()
        return json.loads(row["detail"]) if row else None

    def snapshot(self, tenant_id):
        """某租户账本快照（给页面展示库存/余额），严格不含其他租户数据。"""
        tid = _require_tenant(tenant_id)
        state = self.load_state(tid)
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
        return {"tenant_id": tid, "products": products, "stocks": stocks, "members": members}
