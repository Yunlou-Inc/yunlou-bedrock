# Odoo 17 社区版 + 自定义 addons（ylb_*）
FROM odoo:17.0

USER root

# 安装运维与调试所需系统包（保持最小）
RUN apt-get update \
    && apt-get install -y --no-install-recommends \
        cron \
        curl \
        vim-tiny \
    && rm -rf /var/lib/apt/lists/*

# 复制自定义模块到镜像（compose 也挂了卷，双保险：镜像自带 + 开发热更新）
COPY addons/ /mnt/extra-addons/

USER odoo
