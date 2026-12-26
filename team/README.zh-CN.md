# Hercules 团队版 · 中文部署与使用说明

> 只需部署镜像时，优先使用 [deploy 独立部署包](../deploy/README.md)。下文的 team/up.sh 使用命名卷，与独立部署目录的本地数据分开。

基于 TestZeus Hercules 2.3.2（33a3d956），适用于同一可信团队的内网测试。使用内置 Agent，无需 DSH、OpenCode 或宿主桌面。团队入口由独立网关提供，原项目界面使用 React。每个项目按需启动一个只监听回环地址的 Hercules 服务。

## 1　启动

默认镜像为 `ghcr.io/xbl916/hercules-team:team-v1.0.0-rc.5`。新包首次发布后可能为私有。若拉取返回 denied，请使用有读包权限的 GitHub 账号执行 `docker login ghcr.io -u 用户名`，在密码提示下输入具备 read:packages 的 classic PAT。不要将令牌写入仓库。镜像发布使用 Actions 自动令牌，无需在仓库添加 PAT。

准备 Linux、Git、Python 3、Docker Engine 和支持 `--wait` 的 Docker Compose v2。服务器只需拉取 GHCR 中的 Linux amd64 成品镜像，不需要编译。推理服务可以在另一台机器。

```bash
git clone -b team-v1 --single-branch https://github.com/xbl916/testzeus-hercules.git
cd testzeus-hercules
bash team/up.sh
```

首次启动在终端依次输入 vLLM 的 Base URL（含 /v1，不含 /chat/completions）、对外模型名和密钥。密钥输入不回显。跨主机时使用推理机的局域网 IP，容器中 127.0.0.1 指自身。同机用 host.docker.internal 需要 vLLM 监听容器可达的地址。

脚本默认在全部网卡发布 7373。浏览器打开 `http://服务器内网IP:7373/`，账号 **admin**。在服务器本机用以下命令查看首次生成的密码，登录后在首页修改。

```bash
grep '^ADMIN_PASSWORD=' team/.env
```

密码仅初始化空库。修改 .env 不会重置现有账号。请勿提交 .env、models.json、运行数据和日志。仅在可信内网测试，配置防火墙限制访问范围。对外使用前设置 TLS 反向代理，并在 team/.env 中设置 PUBLIC_ORIGIN 为浏览器访问的完整源（含协议及非默认端口，末尾无斜线），转发 WebSocket 并关闭 SSE 缓冲。只让代理访问时可设置 BIND_IP=127.0.0.1。修改后重新执行启动脚本。

### 直接配置兼容服务

若不使用 vLLM，可在首次运行前执行以下命令，编辑 JSON 仅保留实际使用的配置。

```bash
cp team/models.example.json team/models.json
chmod 600 team/models.json
vi team/models.json
bash team/up.sh
```

系统管理员可在首页的模型服务管理中添加、编辑、获取模型列表、测试文本连接和删除配置。已被引用的配置须先切换全部相关项目后才能删除。支持 `vllm`、`openai-compatible`，调用 OpenAI Chat Completions，使用 Bearer 密钥。模型需能遵循结构化输出要求。仅提供 Responses API、特殊签名或私有协议的服务需要额外适配。远端服务请使用 HTTPS。只为自己控制的内网地址设置 local=true。选择远程模型会将测试内容发送给该服务，视觉模式下可能包含敏感页面截图。

配置字段 vision 控制默认图片能力，vLLM 默认打开，其他兼容服务默认关闭。开通前核实模型可接收 image_url 数据。Hercules 仍按任务、模型能力缓存和外发策略决定使用图片的时机。ego_options 控制 Ego 模式下本地决策器每组候选上限（8～128，默认16），文字预算仍会触发分组。建议先用同一套用例实测16和32。MODEL_PARALLEL 在 team/.env 中设置跨项目 Chat Completions 并发，默认1，不控制外部 DSH 请求或模型发现请求。

## 2　账号和项目

1. 管理员创建项目、选择模型和默认引擎，在账号管理里新建用户。密码至少12位。
2. 在项目卡片展开“项目设置与成员”，选择账号和角色后更新。移除成员或停用账号会阻止后续访问。平台管理员可管理所有项目和模型。项目管理员可维护成员、环境和默认引擎，测试人员可创建编辑用例、发起测试、控制自己的任务。只读成员可查看用例和历史证据，禁止写入和实时画面。共享项目内的测试数据和报告对成员可见。
3. 点击“进入项目”，在用例库创建用例或选择示例。先使用自己有权测试的演示站点和专用测试账号。项目侧栏可回到管理台。不同项目的 URL 带独立项目编号，可在不同标签页打开。
4. 左侧选择“项目默认引擎”、Playwright 或 Ego。选择在当前标签页该项目内生效，对随后提交的单次、目录批量和重跑任务有效。选择后启动任务，已提交任务不随设置改变。探索任务及未改造的执行路径沿用原生逻辑。
5. 运行详情查看实时画面。先暂停，再点接管，输入后交还并继续。控制权按用户在最近一次控制后保留30秒，遇到占用时等待释放。支持原版点击和输入。完整拖拽、剪贴板及 DSH 的 H.264 推流尚未移植。
6. 完成后查看在线证据及录像，点击“下载独立 HTML 报告”。报告包含步骤、预期、实际、耗时和可用的普通截图（总预算12 MiB），不嵌入录像。原生 run.json、JUnit、其他附件仍在项目目录。敏感信息保护或关闭录像等设置可能让视频不可用。

## 3　Ego 的范围

Playwright 模式保留原版。Ego 是 Chromium 混合执行方式，使用 DSH 所带 MIT Ego SDK 的 snapshotRaw、click、fill，绑定当前 Playwright 页面 CDP 会话，无需暴露远程调试端口。以 Hercules 定位的真实节点取得 backendNodeId，再用 Ego 快照核验并操作。当前每次目标动作单独启动 Node 子进程。页面生命周期、候选定位、断言、特殊输入类型、导航和其他动作保留 Hercules 实现。自动填入后仍可能触发原生回读和补填。跨域 iframe、Shadow DOM 或页面重绘后找不到节点时可能失败，请检查现场后选择原版重跑，避免重复提交。尚未做速度承诺，也未复制整个 DSH Agent。

上游运行时来源为 [dsh-ego-browser c6b72aad](https://github.com/omdsh-dev/dsh-ego-browser/tree/c6b72aad1409a2b8b0912fc7f7f1b69b0697f212/runtime)，见 [归属及授权](vendor/THIRD_PARTY_NOTICES.md)。使用其 MIT 运行时子集，未包含 DSH 插件主体。上游工具的 cdpOverride 接口属于内部实现，更新版本需重新执行探针。

## 4　运维与验证

```bash
cd team
docker compose ps
docker compose logs --tail=100 platform
docker compose exec platform python -m team.probe
docker compose exec platform python -m team.check
docker compose stop
docker compose start
```

GitHub Actions 在镜像构建完成后执行上述两个 Python 自检和 Compose 启动检查。失败会阻止推送。probe 在真实 Chromium 页面填入文字、通过原生 LiveView 注入人工输入、点击保存并检查实时 JPEG 和录像。check 用临时目录、模拟模型服务和两个真实项目进程检查权限、API、WebSocket 结束事件、HTML 下载、React 路由和并发。自检不测试你的真实大模型。若容器不允许在构建环境启动 Chromium，请检查构建机进程、内存和共享内存限制。

上线前再用自己的模型跑一条登录和退出用例，观察登录状态、运行步骤、截图、暂停后人工输入、恢复执行及录像回放。检查模型服务是否收到预期图像请求。模型服务不支持图片时新增仅文本配置并切换模型。

- 使用 team/compose.yaml。根目录 compose.yaml 仍是原版。团队镜像未捆绑原版可选 nuclei 扫描器。
- 用户和项目映射在命名卷 /data/team.db，平台新增模型在 /data/profiles.json，初始配置从 team/models.json 只读挂载。RC5 起模型配置自动加密，team/compose.yaml 的主密钥为 /data/.profiles.key，独立部署的主密钥为 ./secrets/profiles.key。请备份配套密钥。只读输入文件里的原始明文请在确认迁移后手动清除，后续使用网页编辑。切换模型会重启空闲项目服务，未结束的任务需先处理。空闲约30分钟后回收无任务进程。
- 每个项目的 /data/编号/home 存放私有配置和服务日志，/data/编号/work/.hercules 存放用例、环境、历史和 runs。备份前停止服务，备份整个 state 卷和 team/.env、team/models.json。不要使用 docker compose down -v，除非确实要销毁数据。
- 更新前备份，记录 git rev-parse HEAD，拉取 team-v1，按需设置 TEAM_IMAGE 后再次运行 bash team/up.sh。回退时指定已验证的旧版本镜像，涉及数据格式变化时一并恢复备份。
- 权限由网关和项目独立目录提供，所有进程在同一容器与系统用户下运行，不能作为不可信租户的安全沙箱。项目管理员可管理其项目测试目标，建议限制容器出口，使用测试账号，禁止访问生产凭据。当前只运行一个网关副本，会话在服务重启后失效。

## 5　按标签发布镜像和部署 ZIP

仅团队版标签触发版本发布。先确认 Fork 已允许 Actions，在包含本工作流的提交上创建一个新标签，例如下一次候选版：

```bash
git switch team-v1
git pull --ff-only
git tag team-v1.0.0-rc.6
git push origin refs/tags/team-v1.0.0-rc.6
```

推送新的 team-v* 标签后，工作流将验证并推送镜像，然后从标签提交的 deploy 模板生成对应版本的 ZIP 和 SHA256SUMS，上传到 [GitHub Releases](https://github.com/xbl916/testzeus-hercules/releases)。候选版本标记为预发布。解压后运行 `bash init.sh` 与 `docker compose up -d`，首次启动可在团队首页添加模型。

发布任务会向 team-v1 分支提交 deploy 下两份 Compose 和 .env.example 的镜像版本变更。旧版本重跑不会降低这些默认版本，已部署服务器的 .env 也不会自动更改。需要仓库允许工作流写入 Releases 和 team-v1。若分支保护阻止写回，请检查 release 任务最后一步。发布包仅含指定模板和说明，不打包实际配置或数据。

在 [Actions](https://github.com/xbl916/testzeus-hercules/actions) 查看 Hercules Team GHCR。自检通过后发布标签同名镜像，只有 team-v数字.数字.数字 格式的正式版额外更新 latest。每次发布使用新标签。如 GHCR 发布失败，可从对应 Actions 运行页下载保留 7 天的离线包，解压后执行 `sha256sum -c SHA256SUMS` 和 `docker load -i hercules-team.tar.gz`。已配置账号和 models.json 的服务器可在 team 目录指定已载入的 TEAM_IMAGE，执行 `docker compose up -d --no-build --pull never --wait`。

部署其他版本时在 team/.env 中增加 `TEAM_IMAGE=ghcr.io/xbl916/hercules-team:team-v1.0.0-rc.5`（仅在对应版本已发布后），重新执行 `bash team/up.sh`。直接使用 Compose 时请保留原来的数据卷、.env 和 models.json，并保持与启动脚本一致的 TEAM_GID。根目录原版服务和团队版相互独立。

## RC3 数据库选择

以下命令在 team 目录执行。原有 compose.yaml 保持 SQLite 默认值。已有 PostgreSQL 时在 .env 设置 TEAM_DATABASE_URL 为专用空库的 postgresql://用户名:密码@主机:5432/库名，特殊字符需 URL 编码。账号需要建 schema 权限。使用外部库时可继续用 up.sh。

需要同时启动 PostgreSQL 16 时，先准备 .env 与 models.json，在 .env 中设置 PG_PASSWORD（可用 openssl rand -hex 24 生成，首次设置后保留），执行：

```bash
docker compose -f compose.yaml -f postgres.yaml up -d
```

之后管理该部署时始终附带两个 -f 参数。PostgreSQL 不映射宿主机端口。平台表在 hercules_core，各项目队列和事件在 hercules_project_编号。用例、环境、模型配置、运行证据及执行检查点仍需 state 卷。单实例平台，不能通过扩容 platform 实现多副本。

从 RC2 或 RC3 SQLite 迁移前，清空待执行任务并停服，备份整个 state 卷、.env 和 models.json。保留同一 state 卷，配置新的空库，在 .env 中加 TEAM_IMPORT_SQLITE=1 后启动。核对账号、授权、历史报告后删除该行并重建平台容器。旧 SQLite 文件不再更新。回滚需恢复迁移前完整备份，迁移后新增记录不能自动回写。请勿删除 .postgres-id，它用于核对数据卷与数据库是否配套。PostgreSQL 模式需停平台并同时备份 pg_dump 和 state 卷，内置库也可停全套服务后备份两个卷。不要将生产库用于 team.check 或 team.check_import。
