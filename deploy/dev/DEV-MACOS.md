# 项目本地开发指南（macOS 10.15+，不用 Docker）

> 适用：在本机跑**这个项目自身**的代码——纯逻辑判据（账本/对账/促销/切换）、
> 硬件桥接服务、对账与迁移脚本。所有命令只针对本仓库，不依赖外部环境。
> 配套：[RUNBOOK.md](../RUNBOOK.md)（生产 Docker 部署）、[12-工程规范](../../docs/12-工程规范.md)。

## 先把范围说清楚（重要）

本项目的核心资产是**不依赖 Odoo、不依赖数据库**的纯逻辑判据：

- `tests/` 下 **143 项测试**：金额守恒、会员余额、库存、促销分摊、对账、切换、生鲜解析、多店调拨、离线加固……全部只用 Python 标准库 `decimal`。
- `bridge/` 硬件桥接：独立 FastAPI 服务（小票机/钱箱/扫码枪），只监听 `127.0.0.1`。
- `scripts/` 脚本：对账、迁移、切换判据，喂入 CSV/JSON 数据即可运行。

因此本地开发**只需要 Python**，不需要 clone Odoo 源码、不需要 PostgreSQL、不需要 Docker。

> 你已安装的 PostgreSQL 属于**生产 Docker 编排里 Odoo 承载层**的数据库。当前阶段（P0–P6 代码落地）项目不连库，所以本地不用碰它——等进入需要起真实 Odoo 实例的联调阶段，再按 [RUNBOOK](../RUNBOOK.md) 的 Docker 路线走。这里不让你去研究 Odoo，是因为项目现在还没有到那一步。

---

## 0. 前置条件

```bash
# 1) Xcode 命令行工具（若本机已装可跳过）
xcode-select --install

# 2) Python 3.11（项目需 3.8+；用 Homebrew 装一个，不动系统 Python）
brew install python@3.11
python3.11 --version
```

> 不用装 PostgreSQL、不用 clone Odoo。若本机没有 Homebrew，用 pyenv 装 Python 3.11 亦可。

---

## 1. 一键初始化（建 venv + 装依赖 + 测试自检）

```bash
cd yunlou-bedrock
bash deploy/dev/setup_macos.sh

# 若多版本 Python 共存，显式指定 3.11：
PYTHON_BIN=$(brew --prefix python@3.11)/bin/python3.11 bash deploy/dev/setup_macos.sh
```

它只做三件事（幂等，可重复跑）：

1. 在项目根建 `.venv`（已 gitignore）
2. pip 装 `requirements-dev.txt`（FastAPI 桥接 + pytest + flake8）
3. 跑一次全量测试自检 —— 应 **143 passed**

---

## 2. 日常跑测试（本地绿灯 = CI 绿灯）

```bash
bash deploy/dev/run_tests.sh
```

等价于 CI 的两条命令（见 `.github/workflows/ci.yml`）：

```bash
PYTEST_DISABLE_PLUGIN_AUTOLOAD=1 .venv/bin/python -m pytest -q tests/
.venv/bin/flake8 --max-line-length=100 --extend-ignore=E501,W503 tests/
```

> `PYTEST_DISABLE_PLUGIN_AUTOLOAD=1` 用来规避 macOS 上偶发的第三方 pytest 插件冲突，不影响测试结果。

---

## 3. 起硬件桥接服务（可选，连真硬件时）

```bash
bash deploy/dev/start_bridge.sh --reload     # --reload：改代码自动重启
curl http://127.0.0.1:8765/status            # 健康检查
```

接口（依据 [10-模块与接口规划](../../docs/10-模块与接口规划.md) 3.3）：

| 方法 | 路径 | 作用 |
|---|---|---|
| GET | `/status` | 各硬件在线状态 |
| POST | `/print/receipt` | 打印小票（可选同时弹钱箱） |
| POST | `/drawer/open` | 弹钱箱 |
| POST | `/scale/plu` | 下发 PLU 到标签秤（P6 预留，当前明确返回未实现） |
| GET | `/scale/read` | 读秤重量（标签秤方案不用，预留） |

> 桥接只监听 `127.0.0.1`，不暴露公网（见 [28-安全与权限方案](../../docs/28-安全与权限方案.md)）。
> 端口可用 `deploy/dev/local.env` 的 `BRIDGE_PORT` 覆盖；该文件可选，不建也能起。

---

## 4. 跑脚本样例（纯逻辑，喂数据即可）

三个判据脚本可直接用样例数据跑，不需要数据库：

```bash
# P4 逐日对账：会员余额双轨 / 订单逐笔 / 四方对账 / 连续7天清零
.venv/bin/python scripts/reconcile_daily.py

# P5 切换判据：Go/No-Go / 基准冻结 / 首日日结 / 回滚触发
.venv/bin/python scripts/cutover.py

# 余额迁移：解析 CSV、校验总额 S=S′、N=N′
.venv/bin/python scripts/migrate_balance.py
```

这些脚本是"判据 + 数据夹具"的组合；接真实数据时，由 Odoo 侧脚本负责拉数喂进来——
但那属于联调阶段，本地先用样例数据验证判据本身。

---

## 5. 日常开发闭环

| 动作 | 命令 |
|---|---|
| 改了判据逻辑 | `bash deploy/dev/run_tests.sh`（143 项全跑） |
| 改了桥接代码 | `start_bridge.sh --reload` 自动重启 + `curl /status` |
| 改了金额口径 | 先跑 `tests/test_money.py`，确认金额守恒 |
| 对账自检 | `bash deploy/dev/run_tests.sh` 含 P4 对账判据用例 |
| 停服务 | 桥接终端 Ctrl-C |

**铁律**：CI 不绿不合并。本地 `run_tests.sh` 全绿再提交。

---

## 6. 常见坑（macOS 10.15）

| 现象 | 原因 | 处理 |
|---|---|---|
| `venv` 创建失败 | Python 太旧（系统自带 3.7） | `PYTHON_BIN=$(brew --prefix python@3.11)/bin/python3.11 bash setup_macos.sh` |
| pytest 报插件错误 | 本机第三方插件冲突 | 已用 `PYTEST_DISABLE_PLUGIN_AUTOLOAD=1` 规避；勿手工去掉 |
| 桥接端口被占 | 8765 已用 | 改 `deploy/dev/local.env` 的 `BRIDGE_PORT` |
| flake8 找不到 | 未装依赖 | 重跑 `setup_macos.sh` |
| 想连真打印机/扫码枪 | 硬件未接 | 接本机串口/网口后起桥接；判定失败全部可见，不假装成功 |

---

## 7. 与 Docker 生产方案的关系

- 本地（本文）跑**项目自身的纯逻辑与桥接**，追求"改完即见效、能断点、连真硬件"。
- 生产（`deploy/docker-compose.yml`，见 [RUNBOOK](../RUNBOOK.md)）用 Docker 编排 Odoo + PostgreSQL + Redis，追求"可迁移、可回滚、可编排"。
- 两者共用同一份 `addons/` 与文档判据，CI 一视同仁。
- 真机硬件、支付/税控 SDK 的验收仍按 RUNBOOK 在实际环境完成——本地纯逻辑判据不能替代真机实测。

## 一句话

> 本地开发只跑这个项目本身：Python + 143 项判据 + 硬件桥接，不碰 Odoo、不碰数据库、不用 Docker。
