#!/usr/bin/env bash
# 仅在本地生成配置，不联网、不启动容器、不覆盖已存在的文件。
set -euo pipefail
cd "$(dirname "$0")"
umask 077
set -C
if [[ ! -e .env ]]; then
    admin=$(openssl rand -hex 24)
    pg=$(openssl rand -hex 24)
    sed -e "s/^ADMIN_PASSWORD=$/ADMIN_PASSWORD=$admin/" \
        -e "s/^PG_PASSWORD=$/PG_PASSWORD=$pg/" .env.example > .env
    echo "已创建 .env，管理员和数据库密码已分别随机生成。"
fi
if [[ ! -e models.json ]]; then
    cat models.json.example > models.json
fi
echo "请检查 .env 和 models.json，填好模型地址和模型名后执行 docker compose up -d。"
