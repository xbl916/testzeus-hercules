#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")"
umask 077
docker compose version >/dev/null
export TEAM_GID=$(id -g)
if [[ "$TEAM_GID" == 0 ]]; then TEAM_GID=1000; fi
if [[ ! -e .env ]]; then
    pass=$(od -An -N18 -tx1 /dev/urandom | tr -d ' \n')
    printf 'ADMIN_PASSWORD=%s\nMODEL_PARALLEL=1\nBIND_IP=0.0.0.0\nPORT=7373\nPUBLIC_ORIGIN=\n' "$pass" >.env
    echo "初始管理员为 admin。随机密码保存在 team/.env，请登录后修改。"
fi
if [[ ! -e models.json ]]; then
    python3 - <<'PY'
import json,getpass,os
with open('/dev/tty','r') as tty:
    def prompt(text,default):
        print(text+" ["+default+"]: ",end="",flush=True)
        return tty.readline().strip() or default
    url=prompt('vLLM Base URL','http://host.docker.internal:8000/v1')
    name=prompt('模型名称','Qwen3.5-VL')
    key=getpass.getpass('API Key（允许留空）: ')
with open('models.json','x') as f:
    json.dump({'Qwen4':dict(provider='vllm',base_url=url,model=name,api_key=key,local=True)},f,indent=2)
PY
fi
# Allow the container supplemental group to read only this config.
if [[ "$(id -u)" == 0 ]]; then chgrp "$TEAM_GID" models.json; fi
chmod 640 models.json
docker compose --env-file .env -f compose.yaml pull platform
docker compose --env-file .env -f compose.yaml up -d --no-build --pull never --wait
docker compose --env-file .env -f compose.yaml port platform 7373
