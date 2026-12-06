# macOS 原生本地开发指南（不用 Docker）

> 适用：macOS 10.15+，已安装 PostgreSQL，想直接在本机跑 Odoo 17 + 自研模块 + 硬件桥接。
> 目标：一条龙从零起本地环境；**所有密码只存本地 `local.env`，禁止入库**。
> 配套：[RUNBOOK.md](../RUNBOOK.md)（Docker 生产部署）、[12-工程规范](../../docs/12-工程规范.md)。

## 为什么单独给一条原生路线

生产用 Docker（编排、隔离、可迁移），但本地开发为了**改代码即时生效、IDE 断点调试、连本机硬件**，直接用源码跑更顺手。两条路线共享同一套 addons 和判据，CI 一视同仁。

---

## 0. 前置条件（你已装 PostgreSQL，其余按需补）

在终端执行，缺什么装什么：

```bash
# 1) Xcode 命令行工具（编译 lxml/psycopg2 等 C 扩展必需）
xcode-select --install

# 2) Python 3.11 —— Odoo 17 需要 3.10+，macOS 10.15 自带 Python 太旧
brew install python@3.11
#    若不用 Homebrew：pyenv install 3.11.9 + pyenv local 3.11.9

# 3) 确认 PostgreSQL 在跑（你已装，验证即可）
pg_isready -h 127.0.0.1 -p 5432
psql -l            # 能列出数据库即 OK
```

> **Homebrew PG 的认证坑**：brew 装的 PostgreSQL 默认 superuser = 你的 macOS 登录用户名，且用 `trust` 或 `peer`。
> 本方案全部走 `127.0.0.1:5432` TCP，并在 `init_db.sh` 里用 `$(whoami)` 连 PG 建角色/库。
> 若你的 PG 用别的账号体系，按报错提示手工建角色即可（脚本会打印 SQL）。

---

## 1. 获取 Odoo 17 源码

```bash
# clone 到任意目录（例如 ~/Projects/odoo-17），后面 ODOO_SRC 填它
mkdir -p ~/Projects
git clone --depth 1 --branch 17.0 https://github.com/odoo/odoo.git ~/Projects/odoo-17
```

> 国内网络慢可用镜像：`https://gitee.com/mirrors/odoo.git`（同样 `--branch 17.0`），
> 但需自行确认镜像与官方 17.0 一致。源码根目录必须有 `odoo-bin` 和 `requirements.txt`。

---

## 2. 配置本地环境变量

```bash
cp deploy/dev/local.env.example deploy/dev/local.env
```

编辑 `deploy/dev/local.env`，按本机实际填写：

| 变量 | 说明 | 示例 |
|---|---|---|
| `PG_HOST/PORT` | 本地 PG | `127.0.0.1` / `5432` |
| `PG_USER/PASSWORD` | **给 Odoo 用的角色**，自定义一个 | `ylbdev` / 你自己设的密码 |
| `PG_DB` | 开发库名 | `ylb_dev` |
| `ODOO_SRC` | 第 1 步 clone 的绝对路径 | `/Users/you/Projects/odoo-17` |
| `ODOO_HTTP_PORT` | Odoo 端口 | `8069` |
| `ODOO_ADMIN_PASSWD` | 主密码（本地随意，别用生产密码） | 自定义 |

> ⚠️ 示例里的 `ylbdev_local_pwd`、`local_admin_passwd` 请改成你自己的值；`local.env` 已被 `.gitignore` 忽略。

---

## 3. 一键初始化环境

```bash
bash deploy/dev/setup_macos.sh
```

它做五件事（幂等，可重复跑）：

1. 读 `local.env` 并校验必填项
2. 在项目根建 `.venv`（已 gitignore）
3. pip 装 `requirements-dev.txt` + Odoo 源码 `requirements.txt`
4. 校验 `ODOO_SRC/odoo-bin` 存在
5. 渲染生成 `deploy/dev/odoo.conf`（已 gitignore）

> 若 `pip install` 编译 `lxml`/`psycopg2` 报错，见第 8 节排错。

---

## 4. 初始化数据库 + 安装模块

```bash
bash deploy/dev/init_db.sh
```

它会：

- 检查/创建 PG 角色 `PG_USER`（LOGIN + CREATEDB）和数据库 `PG_DB`（幂等）
- 用 `odoo-bin -i ... --stop-after-init` 安装一期模块：
  `base/web/mail/product/stock/point_of_sale` + 自研 `ylb_base … ylb_hardware`

> **二期模块默认不装**：`ylb_scale / ylb_promo_pro / ylb_multi_store / ylb_offline` 按
> [18-P6施工卡](../../docs/18-P6施工卡.md) 需单独门禁放行后再装。要本地试装可追加：
> `.venv/bin/python ODOO_SRC/odoo-bin -c deploy/dev/odoo.conf -d ylb_dev -i ylb_scale --stop-after-init`

---

## 5. 启动服务（两个终端）

**终端 A — Odoo：**

```bash
bash deploy/dev/start_odoo.sh
```

访问 `http://127.0.0.1:8069`，用 `admin` / 你设的 `ODOO_ADMIN_PASSWD` 登录。
`odoo.conf` 已开 `dev=reload`，改 py 文件会自动重载。

**终端 B — 硬件桥接：**

```bash
bash deploy/dev/start_bridge.sh --reload     # --reload 改代码自动重启
curl http://127.0.0.1:8765/status            # 健康检查
```

> 桥接只监听 `127.0.0.1`，不暴露公网。真机调试时把打印机/扫码枪接到本机，桥接服务通过串口/网口转发。

---

## 6. 跑测试（不需要 Odoo 运行时）

账本、促销、对账、切换判据都是纯逻辑，直接跑：

```bash
.venv/bin/python -m pytest -q tests/
.venv/bin/flake8 --max-line-length=100 --extend-ignore=E501,W503 tests/
```

当前应 **143 passed**。CI 用同样命令（见 `.github/workflows/ci.yml`）。

---

## 7. 日常开发闭环

| 动作 | 命令 |
|---|---|
| 改了模型字段/XML | Odoo 重启或 `dev=reload` 自动生效；必要时 `-u ylb_xxx` 升级模块 |
| 升级某模块 | `.venv/bin/python $ODOO_SRC/odoo-bin -c deploy/dev/odoo.conf -d ylb_dev -u ylb_product --stop-after-init` |
| 跑单测 | `.venv/bin/python -m pytest -q tests/` |
| 对账自检 | 见 [RUNBOOK 第 4 节](../RUNBOOK.md) |
| 停服务 | 对应终端 Ctrl-C |

**升级模块完整写法**（把变量替换为你的实际值）：

```bash
.venv/bin/python <ODOO_SRC>/odoo-bin \
  -c deploy/dev/odoo.conf -d ylb_dev \
  -u ylb_product --stop-after-init
```

---

## 8. 常见坑（macOS 10.15 专项）

| 现象 | 原因 | 处理 |
|---|---|---|
| `pip install lxml` 编译失败 | 缺 libxml2/libxslt 或 Xcode CLT | `xcode-select --install`；`brew install libxml2 libxslt` 后 `pip install lxml --no-binary :all:` |
| `psycopg2` 装不上 | 缺 libpq/PG 头文件 | `pip install psycopg2-binary`（脚本装 Odoo requirements 时若失败可手动补） |
| Odoo 起不来报 `No module named 'psycopg2'` | venv 没装 Odoo 依赖 | 重跑 setup 或 `pip install -r $ODOO_SRC/requirements.txt` |
| 连 PG 报 `peer authentication failed` | 走了 Unix socket | 确认 `odoo.conf` 里 `db_host=127.0.0.1`（TCP），不要用空 host |
| `createdb: permission denied` | 当前用户非 PG superuser | 用 `psql -U postgres` 手工执行脚本打印的 `CREATE ROLE ... CREATEDB;` |
| `addons_path` 找不到模块 | ODOO_SRC 路径错 | 确认 `$ODOO_SRC/addons` 和 `$ODOO_SRC/odoo/addons` 都存在，且有 `odoo-bin` |
| 页面样式缺失/空白 | Odoo 未装 web | `init_db.sh` 已含 `web`；若仍异常，清浏览器缓存或 `-u web` |
| Python 版本报错 | 用了系统 Python 3.7 | setup 用 `PYTHON_BIN` 指定 3.11：`PYTHON_BIN=$(brew --prefix python@3.11)/bin/python3.11 bash setup_macos.sh` |

---

## 9. 与 Docker 生产方案的关系

- 本地原生（本文）和 `deploy/docker-compose.yml`（生产）**共用同一份 addons 与文档判据**。
- 本地验证通过的功能，进 staging 仍走 Docker，门禁不变（CI 不绿不合并、对账不平不切换）。
- 二期模块、真实硬件、支付/税控 SDK 的真实验收仍按 [RUNBOOK](../RUNBOOK.md) 执行，本地原生只加速开发迭代。

## 一句话

> 本地原生开发追求"改完即见效、能断点、连真硬件"；生产 Docker 追求"可迁移、可回滚、可编排"。
> 两者不是二选一，而是同一套代码在开发态与生产态的两种跑法。
