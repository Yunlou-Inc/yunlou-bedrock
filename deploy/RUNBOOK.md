# 云楼·磐石 运行部署手册（RUNBOOK）

> 面向：技术负责人 / 运维值班。目标是**照着敲就能起、能停、能备份、能对账、能回滚**。
> 配套：[26-部署与运维方案](../docs/26-部署与运维方案.md)、[27-切换与回滚方案](../docs/27-切换与回滚方案.md)、[22-对账与资金核验方案](../docs/22-对账与资金核验方案.md)。
> 铁律：**CI 不绿不合并；对账不平不切换；无备份不变更；任何变更有回滚路径。**

> **两条运行路线，按场景选**：
> - **生产 / staging**：本文 Docker Compose 编排 Odoo + PostgreSQL + Redis（第 1 节起）。
> - **本地开发（macOS 10.15+，不用 Docker）**：见 [deploy/dev/DEV-MACOS.md](dev/DEV-MACOS.md)，只跑项目自身的纯逻辑判据（143 项测试）与硬件桥接，不碰 Odoo / 数据库，改代码即时生效。
> 两条路线共用同一份 addons 与文档判据，CI 一视同仁。

---

## 0. 环境与前置

| 项 | 要求 |
|---|---|
| 服务器 | 云上 8C16G（prod），Docker 20+ / Docker Compose v2 |
| 域名/证书 | HTTPS + 有效证书（支付回调、商城 API 必需） |
| 端口 | Odoo `8069`（可配）、硬件桥接 `8765`（店内局域网，不公网暴露） |
| 环境分级 | dev（本地造数据）→ staging（UAT/并行验证）→ prod（真实营业） |

> 真 `.env` 含数据库密码、支付/税控密钥，**禁止入库**（见 [12-工程规范](../docs/12-工程规范.md)、`.gitignore`）。

---

## 1. 首次部署（从零起系统）

```bash
# 1) 取代码
git clone https://github.com/Yunlou-Inc/yunlou-bedrock.git
cd yunlou-bedrock

# 2) 生成真环境变量并填好密码/密钥（参照模板逐项填写）
cp deploy/.env.example deploy/.env
vim deploy/.env          # 必填：PG_PASSWORD / ODOO_ADMIN_PASSWORD / 支付税控凭证

# 3) 校验 compose 配置（不会真正启动）
docker compose -f deploy/docker-compose.yml config >/dev/null && echo 'compose 配置 OK'

# 4) 构建 Odoo 镜像并后台启动全部服务
docker compose -f deploy/docker-compose.yml up -d --build

# 5) 等待健康检查通过（db/redis 均 healthy）
docker compose -f deploy/docker-compose.yml ps
```

启动后浏览器访问 `http://<服务器>:8069`，用 `ODOO_ADMIN_PASSWORD` 登录，进入 Apps 安装业务模块。

**模块安装顺序（依赖由 manifest 保证，按顺序装便于排错）**：

```
ylb_base → ylb_pos_ext → ylb_product → ylb_member → ylb_inventory
→ ylb_promo → ylb_payment → ylb_fiscal → ylb_hardware
```

> 二期模块 `ylb_scale / ylb_promo_pro / ylb_multi_store / ylb_offline` **默认不装**。
> 按 [18-P6施工卡](../docs/18-P6施工卡.md)，每个功能上线前须重走 P4 并行验证一周、单独门禁放行后再装。

---

## 2. 日常起停与巡检

```bash
# 查看状态
docker compose -f deploy/docker-compose.yml ps

# 查看日志（排错第一步）
docker compose -f deploy/docker-compose.yml logs -f odoo
docker compose -f deploy/docker-compose.yml logs --tail=100 backup

# 停止 / 启动（不删数据卷）
docker compose -f deploy/docker-compose.yml stop
docker compose -f deploy/docker-compose.yml start

# 完整重启
docker compose -f deploy/docker-compose.yml restart

# 仅重建 odoo（改了代码后）
docker compose -f deploy/docker-compose.yml up -d --build odoo
```

**每日巡检清单**（对应 [26 号方案](../docs/26-部署与运维方案.md) 第五节监控）：

| 检查 | 命令/位置 | 正常判据 |
|---|---|---|
| 三服务存活 | `docker compose ps` | db/redis/odoo 均 Up & healthy |
| 备份任务 | `docker logs ylb_backup` | 当日有备份完成日志 |
| 磁盘空间 | `df -h` | 未超阈值 |
| 硬件桥接 | `curl :8765/status`（店内） | 200 且各设备 ok |
| 对账差异 | 见第 4 节 | 差异为 0 |

---

## 3. 数据迁移（仅会员余额表）

> 依据 [21-数据迁移方案](../docs/21-数据迁移方案.md)：**不迁全量历史数据，只迁会员余额**。
> 硬门禁：余额汇总 S=S′、笔数 N=N′ 才放行；不等立即停，查清再做。

```bash
# 1) 导出余额 CSV（从旧系统，字段：member_id, balance, last_txn）
# 2) 清洗/匹配后核对汇总（纯逻辑校验，CI 单测覆盖）
python3 -c "
import importlib.util
spec = importlib.util.spec_from_file_location('m','scripts/migrate_balance.py')
m = importlib.util.module_from_spec(spec); spec.loader.exec_module(m)
# rows = 从 CSV 读出的 [(member_id, balance, ...)]，source_total/source_count 为旧系统基准
print(m.verify_totals(source_total, target_total), m.parse_balance_rows(rows)[:1])
"

# 3) 向 Odoo 导入（在 Odoo 环境执行 stored_value.migrate_one，脚本示例见 scripts/）
python3 scripts/import_products.py --help   # 商品导入参考用法

# 4) 双向校验通过 + 财务/店长双签字后，才进入并行双轨（P4）
```

---

## 4. 对账执行（对账为王）

> 依据 [22-对账方案](../docs/22-对账与资金核验方案.md)：四方对账 + 三账合一 + 储值账实。
> 判据都是**不依赖 Odoo 的纯逻辑**（在 CI 中 100+ 单测覆盖），落地脚本把当天数据喂进去。

```bash
# 4.1 订单级逐笔对账（新旧系统按订单号/时间戳/金额对齐）
python3 -c "
import importlib.util
spec = importlib.util.spec_from_file_location('r','scripts/reconcile_daily.py')
r = importlib.util.module_from_spec(spec); spec.loader.exec_module(r)
# new_orders / old_orders 由当天双轨明细导出
res = r.reconcile_orders(new_orders, old_orders)
print('对平:', res['ok'], '差异总额:', res['diff_total'])
print('仅新有:', res['new_only'], '仅旧有:', res['old_only'])
"

# 4.2 四方对账（订单/支付/发票/库存逐单相等）—— 用 reconcile_four_way(records)
# 4.3 会员余额双轨 —— 用 reconcile_member_balances(new, old)
# 4.4 支付对账 —— 用 addons/ylb_payment/scripts/reconcile_payment.py 的 reconcile()
# 4.5 库存对账 —— 用 scripts/reconcile_stock.py（账面 vs 流水累计）
```

**差异处理**：任一差异进人工队列，当天定性（真实错误/双录时差/已知豁免）并销项，**不允许手工改库抹平**（必须留冲正流水）。
**M4 门禁**：连续 7 天差异全部为 0（用 `ConsecutiveZeroCounter` 计数，任一天非 0 归零重计）才可切换。

---

## 5. 备份与恢复演练

```bash
# 手动补一次备份（切换前、重大变更前必做）
docker compose -f deploy/docker-compose.yml exec backup \
  /bin/sh /usr/local/bin/backup.sh

# 查看备份卷内文件（宿主侧）
docker run --rm -v yunlou-bedrock_backup_data:/backups alpine ls -lh /backups

# 异地同步备份到云存储（宿主定时任务，示例）
# rclone copy /path/to/backup_data remote:yunlou-bedrock/backups
```

**恢复演练（每季度一次，staging 上做）**：

```bash
# 1) 停 staging 的 odoo，新建一个临时库恢复
docker compose -f deploy/docker-compose.yml exec -T db \
  pg_restore -U odoo -d odoo_restore < backup_file.sql   # 注意 pg_dump -Fc 格式用 pg_restore

# 2) 起临时实例指向恢复库，跑关键查询 + 第 4 节对账，确认数据完整
# 3) 记录演练结果（时间/执行人/结论），两人原则：至少两人会操作
```

> ⚠️ 生产库 `odoo` 切勿直接覆盖恢复；演练一律在 staging/临时库进行。

---

## 6. 切换与回滚（P5）

> 依据 [27-切换与回滚方案](../docs/27-切换与回滚方案.md)。切换前用 `scripts/cutover.py` 的判据逐项判定。

**切换前（Go/No-Go）**：

```bash
# 用 go_no_go() 判定：7 项前置全绿 + 三方签字 + 现场决策人唯一
# 用 freeze_baseline() 冻结：基准对账差异为 0 才冻结，记录余额/库存/未结单/在途支付快照
# 手动补一次全库备份（第 5 节）
```

**切换日时间线**（详见 27 号方案第三节）：

| 时间 | 动作 |
|---|---|
| 开店前 2h | 最终 Go/No-Go、补备份 |
| 开店前 1h | 健康检查、POS 登录、硬件联调 |
| 开店前 30min | 旧系统冻结写入、记录基准快照 |
| 开店前 15min | 新系统上线、收银员就位、店主首笔验证 |
| 营业中 | 全天盯盘、记录异常 |
| 日结后 | 首日日结四方对账（`first_day_settlement` + `verify_end_balance`） |
| 次日 | 复盘会，稳定或触发回滚 |

**回滚触发**（任一命中立即启动，见 `should_rollback()`）：支付资金异常 / 发票开不出 / 数据丢失或库存严重不符 / 收银中断超 30 分钟 / 店主决定。

**回滚步骤**：停新系统写入 → 接回旧系统 → 从基准快照 + 切换期间流水重算库存/余额 → 逐笔冲正至差异 0 → 恢复旧系统营业 → 复盘根因。
**旧系统封存**：拔网线不删数据（用 `LegacySystemSeal` 状态机逐步推进），冷备份 + 贴日期标签，保留 3 个月（90 天）后评估下线。

> 回滚演练必须在切换前完成一次——事故现场没人有心情临场设计流程。

---

## 7. 故障应急速查

| 现象 | 先查 | 处置 |
|---|---|---|
| POS 打不开 | `docker logs ylb_odoo` / `docker compose ps` | 重启 odoo；仍失败查 db 健康 |
| 支付掉单 | 支付对账 `reconcile()` 找 local_only | 查单找回结果，不自动落单；进人工队列 |
| 发票开不出 | 税控服务商状态、`TAX_SANDBOX` | 合规红线：开不出不上线，必要时回滚 |
| 负库存 | 库存对账 `verify_reconcile` | P0 告警，立即排查超卖来源 |
| 桥接离线 | `curl :8765/status` | 现场查硬件连接；离线按低库存禁售降级 |
| 对账不平 | 第 4 节三类差异分类 | 定位到具体单，当天定性销项，不抹平 |

故障分级 P0（生产不可用/资金库存错误）立即响应并触发回滚；P1 当日；P2 排期。详见 [26 号方案](../docs/26-部署与运维方案.md) 第七节。

---

## 8. 交付与交接物

| 交接物 | 位置 |
|---|---|
| 部署手册 | 本文 + `deploy/docker-compose.yml` / `.env.example` |
| 对账判据 | `scripts/reconcile_daily.py` + `tests/test_reconcile.py` |
| 切换回滚判据 | `scripts/cutover.py` + `tests/test_cutover.py` |
| 二期功能判据 | `addons/ylb_scale|ylb_promo_pro|ylb_multi_store|ylb_offline` |
| 运维方案 | [26 号](../docs/26-部署与运维方案.md) / [27 号](../docs/27-切换与回滚方案.md) |

> 上线不是终点。真正考验自建方案的是半年后还能否稳稳地跑：备份验证过、告警会响、升级不搞崩、人走了有人能接。
