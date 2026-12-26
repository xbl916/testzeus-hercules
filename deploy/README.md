# Hercules 团队版独立部署

只需本目录中的配置和 GHCR 镜像。适用于 Linux amd64、Docker Engine 和 Docker Compose v2。浏览器运行在容器内，宿主机无需桌面。模型服务需另行提供。

## 1. 从 GitHub Releases 下载

在 [Releases](https://github.com/xbl916/testzeus-hercules/releases) 选择目标版本，下载附件中以 hercules-deploy- 开头的 ZIP。请勿选择 Source code。以下命令在只放一个部署 ZIP 的新目录中执行。升级旧部署请先看文末说明。

```bash
unzip hercules-deploy-*.zip
cd hercules-deploy-*/
bash init.sh
# 需要局域网访问时，在启动前将 .env 的 BIND_IP 改成服务器内网地址。
docker compose up -d
```

脚本需要 Bash 和 OpenSSL。它在本地生成 .env 和空的 models.json，已有文件保持不变。管理员和数据库分别使用随机密码。也可以手动复制 .env.example 为 .env，填写两组密码，并创建内容为 `{}` 的 models.json。默认使用内置 PostgreSQL。其他数据库请在启动前按第 3 节选择。

## 2. 在网页添加模型或用文件预设

用 admin 登录团队首页，在「添加模型服务（仅系统管理员）」填写名称、服务类型、Base URL、模型名和可选密钥。内网 vLLM 选择「可信局域网」，多模态测试选择「允许发送截图」，点击「保存配置」。创建项目时选择模型，已有项目在任务结束后通过「项目设置与成员 → 切换模型」更换。

网页新增的配置保存在 ./data/profiles.json，密钥以明文存储，请限制文件和备份的访问权限。网页暂不支持原地编辑、删除或测试连接。参数变化时可用新名称添加后切换项目。选用文件预设时，将 models.json.example 复制为 models.json 并修改下列字段。请勿与网页配置重名。

| 字段 | 填写方式 |
| --- | --- |
| Qwen4 | 平台显示名称。已绑定项目后请保留原名称。 |
| provider | vLLM 填 `vllm`，其他 OpenAI 兼容服务填 `openai-compatible`。 |
| base_url | 替换整个示例地址，含端口和 `/v1`。同宿主机可用 `http://host.docker.internal:8000/v1`，服务须允许容器访问。其他机器使用容器可达的域名或 IP。 |
| model | 把 `YOUR_SERVED_MODEL_NAME` 换成接口 `GET /v1/models` 返回的模型 id，通常对应 vLLM 的 `--served-model-name`。 |
| api_key | 需要认证时填写实际密钥，无认证留空。 |
| local | 内网自建模型填 `true`。外部服务填 `false` 并使用 HTTPS，测试内容和截图可能发往该服务。 |
| vision | 模型支持图片输入时填 `true`。 |
| ego_options | Ego 模式每组候选项数量，范围 8～128，默认 16。 |

支持以不同显示名称添加多个模型对象。JSON 文件不能写注释。未替换地址或模型名占位符时，初始化容器会停止并提示修改。

## 3. 编辑 .env 并启动

默认仅在服务器本机监听。局域网访问请把 `BIND_IP` 改成服务器内网 IP，或使用 `0.0.0.0` 并限制防火墙来源。仅在可信团队使用。反向代理需支持 WebSocket、关闭 SSE 缓冲并配置 PUBLIC_ORIGIN。

| 使用场景 | COMPOSE_FILE | 其他配置 |
| --- | --- | --- |
| 内置 PostgreSQL 16（默认） | docker-compose.yml | 保留随机 PG_PASSWORD，数据库不对外映射端口 |
| SQLite | docker-compose.sqlite.yml | TEAM_DATABASE_URL 保持为空 |
| 外部 PostgreSQL | docker-compose.sqlite.yml | 设置 TEAM_DATABASE_URL，连接示例见 .env.example |

```bash
docker compose config -q
docker compose up -d
docker compose ps -a
docker compose logs --tail 80 init platform
```

访问 `http://服务器地址:7373`，账号 `admin`，初始密码为 .env 中的 ADMIN_PASSWORD。首次登录后改密，修改配置不会重置已有账号。init 成功退出是正常现象。进入项目后可选择 Ego 或 Playwright。详见 [中文使用说明](https://github.com/xbl916/testzeus-hercules/blob/team-v1/team/README.zh-CN.md)。

## 4. 数据、升级和迁移

- 用户、项目、权限、审计、任务队列与历史事件使用所选数据库。用例、配置、截图、录像和报告证据在 `./data`，内置 PostgreSQL 在 `./pgdata`。保持单个 platform 实例。
- 备份时先结束任务，执行 `docker compose down`，保留文件权限并备份整个目录（含隐藏文件）。外部数据库还需同步执行 pg_dump。恢复时使用同一时点的数据和数据库，保留 `data/.postgres-id`。
- 更新模型后执行 `docker compose down && docker compose up -d`。升级前先备份，在 .env 修改 TEAM_IMAGE 为已发布标签，执行 `docker compose pull && docker compose up -d`。
- 旧独立部署升级时先停服备份。保留原目录、models.json、data、pgdata 和原数据库密码。将旧 hercules.env 中的 ADMIN_PASSWORD、MODEL_PARALLEL、PUBLIC_ORIGIN 合并到原 .env，按模板补齐 COMPOSE_FILE、BIND_IP 等选项。先选原数据库类型。替换两份 Compose 后再启动。旧的 team/up.sh 命名卷不会自动导入本目录。
- SQLite 迁移到 PostgreSQL 时，先在原配置下停服备份。保留原 data，按上表选择新的空库，临时设 `TEAM_IMPORT_SQLITE=1` 后启动。核对账号、权限和历史报告后改回 0 并再次执行 `docker compose up -d`。原 SQLite 文件不再更新。回滚需恢复迁移前整套备份，后续变更不会写回旧库。
