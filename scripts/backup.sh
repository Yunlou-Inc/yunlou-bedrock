#!/bin/sh
# 云楼·磐石 数据库备份脚本（容器内执行，由 docker-compose backup 服务调度）
# 每日全库 pg_dump → 压缩 → 按保留天数清理。备份文件落在挂载卷 /backups（对应宿主 backup_data）。
# 异地同步由宿主机定时任务把 backup_data 卷内容推到云存储（见 26-部署与运维方案）。
set -eu

BACKUP_DIR="${BACKUP_DIR:-/backups}"
RETAIN_DAYS="${RETAIN_DAYS:-90}"
STAMP="$(date +%Y%m%d_%H%M%S)"
FILE="$BACKUP_DIR/ylb_${STAMP}.sql.gz"

mkdir -p "$BACKUP_DIR"
echo "[$(date)] 开始备份 $PGDATABASE → $FILE"
pg_dump -Fc "$PGDATABASE" | gzip > "$FILE"

# 清理过期备份（保留最近 N 天）
find "$BACKUP_DIR" -name 'ylb_*.sql.gz' -type f -mtime "+${RETAIN_DAYS}" -print -delete

echo "[$(date)] 备份完成：$FILE"
ls -lh "$FILE"
