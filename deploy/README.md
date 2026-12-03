# elk MCP 团队部署

把 elk MCP 部署成 HTTP 服务（MCP Streamable HTTP）。团队成员在 Windows、macOS 或 Linux 上，用 Claude Code、Codex、Cursor、Claude Desktop 等客户端，通过 URL 加个人 token 连接即可。

```
成员客户端 ──HTTPS + Bearer token──▶ [Caddy/Nginx] ──▶ mcp_http.py ──▶ Kibana/ES（test/stag/prod）
 (Win/Mac/Linux)                                          └─ 可选：/repos 源码 + GitNexus（code_*）
```

- Docker 镜像包含成员凭据加密依赖。原生部署请在运行服务的 Python 环境中执行 `python -m pip install -r scripts/requirements.txt`。
- 与本地 stdio 版（`scripts/mcp_server.py`）共用同一套工具实现，行为一致。
- 鉴权：每个成员一个 token，服务端使用 SHA-256 鉴权。管理台新增或轮换并写入成员文件时，同时保存 Fernet 密文。旧摘要继续有效；持有原文的管理员可以在成员详情中校验并补录。可以按成员开关生产权限（`prod`）和修复权限（`admin`），文件配置支持热加载；环境变量变更需重建容器。
- 成员密钥默认位于成员文件旁的 `tokens.json.key`，可用 `ELK_MEMBER_TOKEN_KEY_FILE` 指定路径。首次写入时生成，请限制服务账号访问并独立备份密钥。恢复时使用与成员文件配套的密钥；丢失密钥不影响现有客户端鉴权，但已保存的密文无法解密。只生成手工配置片段时，请在应用片段后补录原文。

## 控制台访问与管理员登录

| 部署方式 | 浏览器地址 |
| --- | --- |
| 默认 Docker 端口，在服务器本机打开浏览器 | `http://127.0.0.1:8765/admin/` |
| 服务器只监听回环，从办公电脑访问 | 执行 `ssh -L 18765:127.0.0.1:8765 user@服务器`，再打开 `http://127.0.0.1:18765/admin/` |
| Caddy 或外部 HTTPS 反代 | `https://<实际域名>/admin/` |
| 已显式发布端口的内网服务器 | `http://<服务器内网地址>:<宿主机端口>/admin/`，直接配置 TLS 时使用 HTTPS |

1. 打开页面，使用**系统管理员用户名 + 密码**登录（服务端签发 `HttpOnly` + `SameSite=Strict` Session Cookie，退出或修改密码立即吊销旧会话）。AI 客户端继续通过个人 Bearer Token 访问 `/mcp` 与 `/gitnexus/mcp`，自动化脚本仍可使用具名 `admin: true` Bearer Token 调用 `/api/admin/*`；健康检查使用 `/healthz`。
2. **首次初始化与密码重置**：
   - 方式 A（网页首次初始化，推荐）：未在 `config/config.json` 预设管理员时，服务启动会自动生成一次性 `Setup Token` 并打印到服务日志（`docker compose logs elk-mcp`）。首次访问 `/admin/` 页面即可输入 `Setup Token` 与管理员账号密码完成初始化并自动登录，结果直接写回 `config/config.json`。
   - 方式 B（配置文件集中预配置）：在 `config/config.json` 的 `admin_users` 数组中预先写入 `username` 与 `password_hash`（可通过 `python3 scripts/mcp_http.py admin-user hash-password` 生成；若写入临时明文 `password`，服务加载时会自动转存为 `password_hash` 并清除明文）。
   - 方式 C（环境变量引导）：在 `.env` 设置 `ELK_ADMIN_USERNAME` 与 `ELK_ADMIN_PASSWORD` / `ELK_ADMIN_PASSWORD_HASH`，仅在尚无管理员账号时自动写入统一配置。
   - 忘记密码或需运维重置，在部署目录执行：
     ```bash
     docker compose exec elk-mcp python /app/scripts/mcp_http.py admin-user reset-password admin
     ```
     非交互环境可附加 `--generate --must-change` 或 `--password <新密码>`；查看账号列表可执行 `admin-user list`，计算哈希可执行 `admin-user hash-password`。
3. 管理写操作（包括首次页面初始化、修改密码与成员维护）需要浏览器的实际 Origin。默认 Docker 本机端口（`127.0.0.1:8765`）、`--publish 8765` 内网直连（结合宿主机 IP）以及已配置 `ELK_DOMAIN` 的 HTTPS 访问会自动推导允许的 Origin；仅在使用不同本地端口的 SSH 转发（如设 `config/config.json` 的 `http.admin_origin` 为 `http://127.0.0.1:18765`，或在 `.env` 设 `ELK_HTTP_ADMIN_ORIGIN=http://127.0.0.1:18765`）或自定义反代域名时需显式填写。

**旧 token 能否继续用？** 可以，条件是服务仍能加载同一 SHA-256 成员记录，且记录处于启用状态。升级前保留 `.env` 中的 `ELK_HTTP_TOKENS`、挂载的 `config/tokens.json` 和原 `/data` 卷中的 `tokens.json`。默认 Docker 配置会合并这三个来源；自定义 `ELK_HTTP_TOKENS_FILE` 时核对实际路径与挂载。普通成员原有 MCP 权限继续有效；脚本直调 `/api/admin/*` 仍支持具名 `admin: true` Bearer Token。调整权限时修改原条目，避免同一摘要在多个来源重复。

| 现象 | 检查项 |
| --- | --- |
| 页面 404 | 确认镜像包含控制台，反代转发了 `/admin/` 与 `/api/admin/`，且 `ELK_HTTP_ADMIN_UI` 已启用 |
| 登录返回 401 / 503 | 检查用户名与密码是否正确；若提示尚未初始化，执行 `admin-user set-password admin --generate --must-change` 或在 `.env` 配置初始密码 |
| 登录返回 429 | 同一 IP 或用户名连续失败触发限流，按 `Retry-After` 等待后重试 |
| 登录后提示需改密（403） | 首次使用自动生成的初始密码登录后，先完成修改密码再访问其他功能 |
| 登录成功但写操作返回 403 | 检查浏览器 Origin 与 `ELK_HTTP_ADMIN_ORIGIN` / `ELK_DOMAIN` 配置，以及操作所需的生产或源码权限 |

## 1. 服务端部署

### 方式一：Docker（推荐，Linux 服务器）

构建与运行分开：**镜像在开发机或 CI 中从源码构建**，服务器上只放部署目录（一个 `docker-compose.yml`、`.env` 配置），用 docker compose 运行已构建好的镜像。服务器上不需要源码，也不需要预装 Python、node 或 gitnexus。不要在源码仓库的 `deploy/` 目录里直接启动 compose，`docker-up.sh` 检测到源码仓库会拒绝运行。

```
开发机 / CI（源码仓库）                               Linux 服务器（部署目录，如 /opt/elk-mcp）
deploy/build-image.sh ──镜像──▶ 镜像仓库 或 镜像包 ──▶ docker-up.sh → docker compose up -d
                      └─部署包 elk-mcp-deploy-<标签>.tar.gz ─▶ 解压：compose、模板、启动脚本
```

**① 构建镜像**（在源码仓库中执行，需要 Docker 与 buildx）：

```bash
deploy/build-image.sh --save                      # 导出镜像包，适合服务器不能访问镜像仓库
deploy/build-image.sh --image registry.example.com/ops/elk-mcp --push   # 推送到镜像仓库
```

- 构建机需要 Node.js 和 npm。打包脚本会按锁文件在临时目录重建前端并逐文件校验。
- 启用管理台后，在可访问部署地址的客户端执行 `python3 check-admin-ui.py http://127.0.0.1:8765` 验收入口、脚本与样式；使用反代时传入浏览器实际访问的 HTTPS 地址。脚本随部署包提供。
- 镜像只含 Python 服务、前端静态文件与 git；源码定位所需的 node + gitnexus 在服务器上由 compose 安装，见下方「gitnexus」。
- 默认为 `linux/amd64` 构建（Apple Silicon 开发机也能给 x86 服务器出镜像）；ARM 服务器加 `--platform linux/arm64`。
- 标签默认是 `<提交短哈希>`（有未提交改动时加 `-dirty`），同时打 `latest` 标签；镜像带 OCI 标签 `org.opencontainers.image.revision`，可追溯到源码提交。
- 产物都在 `dist/`：部署包 `elk-mcp-deploy-<标签>.tar.gz`（docker-compose.yml、`.env.example`、config 模板、Caddyfile、启动脚本，**不含**任何凭据），`--save` 时另有镜像包 `elk-mcp-image-<标签>.tar.gz`。部署包里的 `.env.example` 已预填本次的 `ELK_IMAGE`。
- 只改 `scripts/` 时会复用已缓存的依赖层（apt），无需重新安装系统软件包。

**② 服务器上部署**：把部署包（和镜像包）拷到服务器，解压到部署目录。部署包只有模板，覆盖解压不会冲掉已有的 `.env` 和 `config/*.json`。镜像/端口/卷映射在 `.env` 中设置，应用配置统一集中在 `config/config.json`（见下方「配置」）。

```bash
sudo tar -xzf elk-mcp-deploy-<标签>.tar.gz -C /opt && cd /opt/elk-mcp
sudo ./docker-up.sh --load /tmp/elk-mcp-image-<标签>.tar.gz   # 首次：载入镜像，创建 .env 与 config/config.json 后退出
sudo ./docker-up.sh                                            # 填好后：启动、等待就绪（未预设管理员时打印 Setup Token）
sudo ./docker-up.sh --image registry.example.com/ops/elk-mcp:<哈希>   # 用镜像仓库时改用 --image
sudo ./docker-up.sh status                                    # 查看状态；另可单独执行 logs 或 down
```

一键脚本首次运行时若尚未配置 ELK 环境，会先从模板创建 `.env` 与 `config/config.json` 后退出；如果你已经提前写好 `config/config.json`，脚本会自动按默认模板补齐缺失的 `.env` 并直接启动，不再中断。启动流程依次为：检查 ELK 环境已配置，镜像不在本机时从镜像仓库拉取，安装 gitnexus（见下方，版本没变时跳过）并在容器内校验，后台启动并等待 `/healthz` 就绪。若未预设管理员账号，脚本会提示用启动日志中的一次性 `Setup Token` 在 `/admin/` 页面完成初始化并自动登录。`--load` 会把 `ELK_IMAGE` 设为镜像包里的镜像；`--image`、`--tls`（同时启动 Caddy）、`--publish 8765`（内网直连）会写进 `.env`（`ELK_IMAGE`、`COMPOSE_PROFILES`、`ELK_HTTP_PUBLISH`），以后直接 `docker compose up -d` 也沿用同样的设置。

Windows（Docker Desktop）在部署目录用 PowerShell 运行 `docker-up.ps1`，参数为 `-Image`、`-Load`、`-Tls`、`-Publish`。

使用一键脚本时，端口映射会读取 `config.json` 的 `http.port`。直接运行 `docker compose up` 且改过容器端口时，请将部署目录 `.env` 中的 `ELK_HTTP_PORT` 设为相同值。使用 Caddy 终止 TLS 时，后端保持 HTTP。

**配置**：容器层参数（镜像、端口、存储目录、Caddy 域名等）放在 `.env`；应用业务配置（ELK 环境、系统管理员 `admin_users`、成员 `tokens` 与加密密钥、GitLab 来源 `gitlab`、HTTP 选项 `http`、源码索引 `code`）统一集中在 `config/config.json`（模板见 `config/config.example.json`），支持热更新与管理台直接写回。兼容旧版通过 `.env` 或独立 `envs.json`/`tokens.json` 升级时，首次启动会自动迁移生成 `config/config.json`。

| 配置 | 环境变量 | 说明 |
|---|---|---|
| ELK 环境 | `ELK_ENVS`、`ELK_DEFAULT_ENV`、`ELK_<环境>_URL` / `_INDEX` / `_USERNAME` / `_PASSWORD`（或 `_API_KEY`）、`ELK_MODE` | 每个环境一组 `ELK_<环境名大写>_*` 变量，未写的项回落到全局 `ELK_<KEY>`；也可以用一个 JSON 数组 `ELK_ENVIRONMENTS`。其余可选项见 [references/mcp-config.md](../references/mcp-config.md) |
| 访问 MCP 的成员 token | `ELK_HTTP_TOKENS` | JSON 数组，每个成员 `{"name","sha256","prod","admin","code"}`，只存 sha256，见[第 2 节](#2-成员管理) |
| GitLab 仓库同步 | `ELK_GITLAB_URL`、`ELK_GITLAB_TOKEN`（或账号密码）、`ELK_GITLAB_GROUPS` 等 | 见[第 4 节](#4-gitlab-仓库同步与服务端-gitnexus) |
| 存储目录 | `ELK_REPOS_DIR`、`ELK_DATA_DIR`、`ELK_GITNEXUS_TOOLS_DIR`、`ELK_CADDY_DIR` | 默认 Docker 数据卷，写宿主机绝对路径则改用该目录，见下方「存储目录」 |
| gitnexus 安装 | `ELK_GITNEXUS_VERSION`、`ELK_NODE_IMAGE`、`ELK_NPM_REGISTRY` | 默认即可，见下方「gitnexus」 |
| 镜像与端口 | `ELK_IMAGE`、`ELK_HTTP_PUBLISH`、`COMPOSE_PROFILES` | 一般由 `docker-up.sh` 的 `--image` / `--load` / `--publish` / `--tls` 写入 |
| HTTP 服务 | `ELK_HTTP_DISABLED_TOOLS`、`ELK_HTTP_ADMIN_UI`、`ELK_ADMIN_USERNAME`、`ELK_ADMIN_PASSWORD` / `ELK_ADMIN_PASSWORD_HASH`、`ELK_ADMIN_SESSION_TTL`、`ELK_HTTP_ADMIN_ORIGIN`、`ELK_HTTP_TRUSTED_PROXIES`、`ELK_HTTP_ALLOWED_ORIGINS`、`ELK_HTTP_CERT` / `ELK_HTTP_KEY` | 控制台开关（默认 1）、初始管理员引导密码与会话 TTL、写接口公开 Origin、可信反代网段；证书等文件放在 `config/`（容器内 `/config`） |

也可以继续用文件：`config/envs.json`（环境；密码可直接写明文，也可写 `env:变量名` 引用 `.env` 中的值）和 `config/tokens.json`（成员 token）。两种方式同时存在时，ELK 环境以环境变量为准（`.env` 中留着 `ELK_ENVS` / `ELK_ENVIRONMENTS` 时 `envs.json` 不生效，用文件时要注释掉模板里的这几行），成员 token 合并生效。通过管理控制台新增的成员写入数据卷中的 `/data/tokens.json`，权限为 `0600`，修改后即时生效。已有 `/config/tokens.json` 与环境变量作为只读来源合并展示；只读配置可在控制台生成修改片段。

主容器以 UID 10001 在 `/app` 运行。Compose 移除主容器的 Linux capabilities 并禁止进程通过执行文件获得额外权限；数据与仓库目录需对该 UID 可写。健康检查在容器内直接启动 Python，按服务端证书配置选择 HTTP 或 HTTPS。两个启动脚本直接等待容器的健康状态。主应用根文件系统只读，临时缓存写入 /tmp。可在 .env 设置 ELK_MEM_LIMIT、ELK_PIDS_LIMIT 及 ELK_INSTALL_MEM_LIMIT；未配置时沿用 Docker 资源限制。

**存储目录**：默认都用 Docker 数据卷（`docker volume ls` 中的 `elk-mcp_*`），在 `.env` 中写宿主机绝对路径即可改到指定磁盘：

| 变量 | 容器内 | 内容 | 默认数据卷 |
|---|---|---|---|
| `ELK_REPOS_DIR` | `/repos` | GitLab clone 下来的仓库（部分 clone） | `elk-mcp_elk-repos` |
| `ELK_DATA_DIR` | `/data` | `cache/worktrees` 下的分支只读副本与 GitNexus 索引（占用随仓库规模变化）、同步与索引日志、调用日志 `cache/mcp.log`、索引登记表 `gitnexus/` | `elk-mcp_elk-data` |
| `ELK_GITNEXUS_TOOLS_DIR` | `/opt/gitnexus` | `gitnexus-install` 安装的 Node、GitNexus 和原生依赖；升级期间还需容纳候选与上一版 | `elk-mcp_gitnexus-tools` |
| `ELK_CADDY_DIR` | Caddy 的 `/data` | 自动申请的 HTTPS 证书（`--tls` 时） | `elk-mcp_caddy-data` |

例如全部放到 `/srv/elk-mcp` 下：

```ini
ELK_REPOS_DIR=/srv/elk-mcp/repos
ELK_DATA_DIR=/srv/elk-mcp/data
ELK_GITNEXUS_TOOLS_DIR=/srv/elk-mcp/gitnexus-tools
ELK_CADDY_DIR=/srv/elk-mcp/caddy
```

`sudo ./docker-up.sh` 会创建这些目录，并把 `ELK_REPOS_DIR`、`ELK_DATA_DIR` 授权给容器用户 uid 10001（另外两个由以 root 运行的容器写入）。改目录后原数据卷中的内容不会自动迁移：仓库重新同步、gitnexus 重新安装、索引重新构建；需要保留时先确认旧容器的实际挂载，再停服并成对迁移数据与仓库目录，保留权限、链接和原备份，检查历史仓库与索引可读后再切换。

**gitnexus**（`code_*` 源码定位与 `/gitnexus/mcp`）：默认服务器上没有 node / gitnexus，由 `docker-compose.yml` 中的一次性服务 `gitnexus-install` 安装，不需要单独配置：

- `gitnexus-install` 用官方 `node:22-bookworm` 镜像执行 `npm install -g gitnexus@<版本>`，连同 node 一起装进数据卷 `elk-mcp_gitnexus-tools`。elk-mcp 等它成功结束后才启动，只读挂载到 `/opt/gitnexus`，并在 compose 中设置 `ELK_CODE_GITNEXUS`、`ELK_GITNEXUS_MCP=1`（node 取同一目录下的 `bin/node`；镜像本身只约定 `ELK_CODE_ROOT=/repos`、`GITNEXUS_HOME=/data/gitnexus`）。node 镜像与 elk-mcp 镜像同为 Debian bookworm，安装时编译的原生模块可以直接运行。
- 安装器按 GitNexus 版本、Node 完整版本及架构复用工具。候选版本在应用镜像内以 UID 10001 实际建立小型索引，通过后切换。查看安装或验证日志可执行 `docker compose logs gitnexus-install gitnexus-activate`。
- 可配置 `ELK_GITNEXUS_VERSION`、`ELK_NODE_IMAGE` 与 `ELK_NPM_REGISTRY`。首次安装或换版本需要能访问镜像仓库和 npm。已有工具卷且显式要求沿用时设置 `ELK_SKIP_GITNEXUS_INSTALL=1`，仍会检查实际可执行文件。
- 升级后若要恢复上一版，在部署目录设置 `ELK_SKIP_GITNEXUS_INSTALL=1`，执行 `docker compose run --rm --no-deps gitnexus-activate python /deploy/activate-tools.py --rollback`，再执行 `docker compose restart elk-mcp`。确认历史索引查询正常后再决定下一次升级。索引与工具分卷存放。

**Linux 宿主机复用**。用 `./docker-up.sh` 部署时，已有工具卷优先。空卷会尝试从部署用户的 PATH 定位 Node 和 GitNexus；sudo 或 nvm 改变 PATH 时，在 .env 设置 `ELK_HOST_NODE` 和 `ELK_HOST_GITNEXUS`。后者支持启动文件、npm 全局前缀或包目录。脚本只读挂载候选，将目标版本的独立 npm 包及 Node 复制到工具卷，在应用镜像内用服务 UID 建立临时索引。验证失败会回退到正常安装。成功时可省去 npm 下载和原生模块编译；Compose 仍使用 Node 初始化镜像。导入后的 Node 是快照，宿主机更新 Node 不会自动替换它。已有卷需要恢复按容器 Node 版本管理时，可切换至新的工具卷。

启动后脚本还会读取部署用户的 `${GITNEXUS_HOME:-$HOME/.gitnexus}/registry.json`。对已通过 `ELK_REPOS_DIR` 或 `ELK_DATA_DIR/cache/worktrees` 映射的同一仓库，检查原地 .gitnexus、HEAD、索引提交及已跟踪文件状态，先在临时登记表执行图查询，再用 `gitnexus index` 登记。已有登记、名称冲突、外置索引和未挂载的个人仓库会跳过。Docker 命名卷继续沿用卷内索引；macOS、Windows 和直接运行 Compose 的部署继续走原有工具卷流程。

**手动部署**（在部署目录中）：

```bash
cp .env.example .env && chmod 600 .env            # 填 ELK_IMAGE、ELK 环境与密码、ELK_HTTP_TOKENS（见第 2 节）、GitLab 令牌等
docker load -i /tmp/elk-mcp-image-<标签>.tar.gz  # 用镜像仓库时跳过，up 会自动拉取
docker compose up -d
curl http://127.0.0.1:8765/healthz                # 返回 ok
```

**升级**：重新执行 ① 构建新标签，在服务器上解压新部署包，再 `./docker-up.sh --load <新镜像包>` 或 `--image <新标签>`；compose 发现镜像变化会重建容器，数据卷保留。回滚时用 `--image` 指回旧标签。

管理控制台的「日志与源码工作台」可从调用审计携带 Trace ID 或仓库引用。查询生产环境需具名管理员具有 `prod` 权限并确认，源码定位和索引操作还需 `code` 权限。只读定位使用已有本地远程引用；手动克隆只接受 `ELK_GITLAB_URL` 对应的仓库地址，并要求本次输入临时凭据。任务结果可在刷新页面后通过「后台任务与诊断」回查。

**从旧版升级**。先记录旧容器 /data 和 /repos 的实际挂载、worktree HEAD、可查询的索引和已知查询结果，保存 .env、config 与成员配置，然后停服。使用一键脚本时，唯一且带 Compose 标签的历史卷对会被复用；遇到残缺卷、多个项目或混合挂载会提示核对。显式设置 COMPOSE_PROJECT_NAME 或两侧存储路径表示管理员已选择映射。手动 compose up 时需自行确认项目和挂载。旧 ELK_IMAGE_TARGET 改为 ELK_IMAGE。

**离线复制**。Linux 本机部署目录需有 Python 3、本地 Docker Engine 和应用镜像。保持源与目标停写；目标必须为空。先运行预演，再去掉 --dry-run 执行。通过 --update-env 在文件与历史查询校验后备份并更新部署配置。历史索引查询需要能运行的同版本工具；旧镜像内置工具可用 --image 指定，工具卷或绝对目录用 --tools-source 指定。不要对复制完成后已恢复写入的服务直接回切，先处理新增数据。

```sh
./docker-migrate.sh --from-project deploy --to-project elk-mcp --dry-run
./docker-migrate.sh --from-project deploy --to-dir /srv/elk-mcp --update-env
```

可选 --include-caddy 同步证书卷；--from-data-vol、--from-repos-vol 可指定非标准源卷。完成后用旧 token 登录，核对挂载、历史 worktree 与查询结果。开发环境可用 `docker compose -f deploy/docker-compose.yml -f deploy/docker-compose.dev.yml up -d` 热挂载前端，该覆写只在源码仓库提供。

- **文件权限**：`.env` 含密码和 token，保持 600，只由宿主机上的 compose 读取。容器以 uid 10001 运行：用宿主机目录做 `ELK_DATA_DIR` / `ELK_REPOS_DIR`，或使用 `config/` 下的文件时，需要让它可读写，`sudo ./docker-up.sh` 会自动 `chown 10001:10001`（文件同时 `chmod 600`）。已有目录里由 root 创建的子目录不会被改动，必要时手动 `sudo chown -R 10001:10001 <目录>`。
- **HTTPS**：服务器有公网域名时，在 `.env` 中设置 `ELK_DOMAIN`，然后运行 `./docker-up.sh --tls`（或 `docker compose --profile tls up -d`），Caddy 会自动申请证书。纯内网的做法见 `Caddyfile` 中的注释，也可以用 `ELK_HTTP_CERT`/`ELK_HTTP_KEY` 由服务直接提供 HTTPS。
- **不走代理、内网直连**：把 `.env` 中的 `ELK_HTTP_PUBLISH` 设为 `8765`，即监听所有网卡。
- **需要源码定位和调用链分析**：gitnexus 已默认安装，再配置 GitLab 仓库同步即可，见[第 4 节](#4-gitlab-仓库同步与服务端-gitnexus)。
- **常驻运行**：容器配置了 `restart: unless-stopped`，进程退出会自动拉起，宿主机重启后随 Docker 一起恢复；只有手动 `down` 或 `stop` 后才不再启动。前提是 Docker 本身开机自启：
  - Linux：`sudo systemctl enable docker`。
  - macOS / Windows 的 Docker Desktop：在设置中勾选 *Start Docker Desktop when you sign in*。Docker Desktop 跟随用户登录启动，没人登录时服务不会运行。如果 Windows 服务器需要无人登录也常驻，可以配置开机自动登录，或改用下面原生部署里的计划任务方式。
- **进程与日志**：镜像以 `tini` 作为 PID 1，`docker stop` 能立即退出，后台索引进程结束后也会被回收；容器日志按 10MB × 5 个文件轮转，不会撑满磁盘。

### 方式二：原生运行（不用 Docker）

将 `deploy/config/config.example.json` 复制为 `deploy/config/config.json`，填写 `elk.environments`。在 `deploy/.env` 中加入以下配置（文件不存在时新建）。相对路径按 `.env` 所在目录解析。

```dotenv
ELK_CONFIG_FILE=config/config.json
ELK_CODE_CACHE=data/cache
```

需要源码分析时，可再设置 `ELK_CODE_ROOT` 指向本机仓库目录。

| 系统 | 做法 |
|---|---|
| Linux | `deploy/service/elk-mcp.service`（systemd），文件头有安装命令 |
| macOS | `deploy/service/com.elk-mcp.plist`（launchd），文件头有安装命令 |
| Windows | 在管理员 PowerShell 中运行 `powershell -ExecutionPolicy Bypass -File deploy\service\install-windows.ps1`（注册为开机自启的计划任务） |

临时试跑，各系统相同：`python3 scripts/mcp_http.py --env-file deploy/.env`（Windows 上用 `python`）。

#### Windows 当前用户部署（无需管理员）

先按上面的步骤填写 `deploy/.env` 和 `deploy/config/config.json`。使用真实 Python 安装路径，或让脚本通过 `py -3` 自动查找：

```powershell
powershell -NoProfile -ExecutionPolicy Bypass -File deploy\native-up.ps1 -InstallStartup
powershell -NoProfile -ExecutionPolicy Bypass -File deploy\native-up.ps1 status
powershell -NoProfile -ExecutionPolicy Bypass -File deploy\native-up.ps1 stop
```

脚本在后台启动服务并等待健康检查；再次启动不会重复创建进程。日志在
`deploy/data/http.stderr.log`。`-InstallStartup` 为当前用户安装登录启动快捷方式，
`stop` 同时停止服务并删除快捷方式。此模式需要用户登录，不提供进程崩溃自动恢复；
无人登录运行和自动恢复请使用上面的 SYSTEM 计划任务或 Docker 部署。

外部 MCP 客户端连接 `http://<Windows 局域网 IP>:8765/mcp`，携带
`Authorization: Bearer <成员 token>`。需设置 `ELK_HTTP_HOST=0.0.0.0`，
并确保网络和主机防火墙允许目标端口。HTTP 仅用于可信内网；公网部署使用 HTTPS。
密码可以保存在被 Git 忽略的 `.env`，由环境 JSON 用 `env:变量名` 引用，也可以直接写在 `envs.json`（同样被 Git 忽略，只让服务账户可读）。
令牌明文和客户端配置应保存在被 Git 忽略、仅当前用户可读的 `deploy/data/`。

### 手动 clone GitLab 仓库

当目标仓库不在 `ELK_CODE_ROOT`、且 GitNexus 索引不存在时，管理员可以直接调用
`code_prepare`，传入 `git_url` 和 `access_token`，可选 `repo_name`、`branch`：

```json
{"name":"code_prepare","arguments":{
  "env":"test","git_url":"https://gitlab.example.com/group/service.git",
  "access_token":"glpat-...","repo_name":"service","branch":"beta"
}}
```

服务会把仓库 clone 到 `ELK_CODE_ROOT` 第一个目录，再创建只读 worktree 和 GitNexus 索引。
`branch` 会作为本次请求的唯一分支来源，同时用于 clone 和后续索引；不传时才使用环境默认分支。
access token 只在本次 Git 操作的进程环境中使用，不写入 URL、remote、配置文件或日志；
此操作会写入服务端代码目录，因此仅 `admin: true` 的成员 token 可用。建议使用仅有
`read_repository` 权限且设置有效期的 GitLab token。

> 原生 Windows、macOS 和 Linux 均支持 `code_prepare` 的后台 GitNexus 索引。服务器上的 ELK 密码只能写 `env:` 引用，`keychain:` 仅 macOS 本机可用。

原生 Windows 也可以通过 `/gitnexus/mcp` 查询已经建立的 GitNexus 索引，并支持 `code_prepare`
后台构建索引。在 `.env` 中启用
`ELK_GITNEXUS_MCP=1`，必要时通过 `ELK_CODE_GITNEXUS` 指定 GitNexus 包目录、
`ELK_CODE_NODE` 指定 `node.exe`，重启服务即可。GitNexus 仅监听本机 `8767`，
外部成员访问 `http://<服务 IP>:8765/gitnexus/mcp`，使用与 ELK 相同的 Bearer token。
此入口沿用该服务账户的 GitNexus 仓库登记表，具有 `code` 权限的成员可以查询其中的全部仓库；
`rename` 和 `group_sync` 被拒绝。新增或更新索引可在目标仓库运行
`gitnexus analyze --index-only`；维护索引前先停止共享服务，完成后重新启动。

## 2. 成员管理

```bash
python3 scripts/mcp_http.py gen-token alice
```

命令会输出两样东西：

1. **token**：只显示一次，通过私密渠道发给成员。
2. **一行 JSON**：追加到 `.env` 中 `ELK_HTTP_TOKENS` 的 JSON 数组（逗号分隔），然后运行 `./docker-up.sh` 重建容器；使用 `config/tokens.json` 时追加到其 `tokens` 数组。

Docker 部署时在部署目录执行 `docker compose exec elk-mcp python /app/scripts/mcp_http.py gen-token alice`，宿主机不需要 Python。

| 字段 | 含义 |
|---|---|
| `prod: true` | 允许查生产。没有此权限时查询生产会被明确拒绝，`code_*` 退回到分支最新提交 |
| `admin: true` | 允许具名成员登录管理控制台、执行 `elk_doctor fix=true`、手动触发仓库同步（`code_repos sync=true`），否则只能查看 |
| `code: false` | 禁止查看源码：`code_*` 和 `/gitnexus/mcp` 都会被拒绝（默认允许） |
| `disabled: true` | 临时停用该成员，删除该行则永久移除 |

`ELK_HTTP_TOKENS` 修改后要重建容器（几秒钟）才生效；`tokens.json` 修改后自动生效，不用重启（Docker 部署挂载的是整个目录，编辑器替换文件也能被感知）。两者可以同时使用，成员合并生效。

## 3. 成员客户端配置

**推荐用 CC Switch 统一管理**：clone 仓库后运行 `./install.sh --mode remote --url https://elk-mcp.example.com/mcp`（Windows 上用 `install.ps1`），默认生成导入页面；通过页面把 MCP 和 Skill 来源导入 CC Switch，再在 Skills 页安装并启用目标应用，由 CC Switch 分发配置。详见[根目录 README](../README.md#安装)。下面的直接配置仅供未使用 CC Switch 的客户端参考。

不想让成员 clone 仓库时，可以用 `team-skill/build.py` 生成一个已填好服务地址的团队版 skill 压缩包分发给成员，解压即用，见 [team-skill/README.md](../team-skill/README.md)。

先把自己的 token 设成环境变量 `ELK_MCP_TOKEN`，这样配置文件里就不用写明文 token：

| 系统 | 命令（设置后重开终端或客户端） |
|---|---|
| macOS（zsh） | `echo 'export ELK_MCP_TOKEN=elk_xxx' >> ~/.zshrc` |
| Linux（bash） | `echo 'export ELK_MCP_TOKEN=elk_xxx' >> ~/.bashrc` |
| Windows | `setx ELK_MCP_TOKEN "elk_xxx"` |

> 以下示例中的 `https://elk-mcp.example.com/mcp` 请换成实际地址。之前在本机用过 stdio 版 elk 的成员，请先在 cc-switch 或 `claude mcp remove elk` 中移除旧条目，避免同名冲突。

### Claude Code（Windows / macOS / Linux 命令相同）

```bash
claude mcp add --transport http -s user elk https://elk-mcp.example.com/mcp --header 'Authorization: Bearer ${ELK_MCP_TOKEN}'
```

- 单引号保证写入的是 `${ELK_MCP_TOKEN}` 这个字面量，Claude Code 连接时才展开。Windows 的 cmd 不认单引号，要改用双引号；PowerShell 可以直接用单引号。
- 验证：`claude mcp list` 中出现 `elk: ... - ✔ Connected`。
- 也可以把配置放进项目的 `.mcp.json` 提交到仓库，团队共享；每个成员首次打开时需确认一次：

```json
{ "mcpServers": { "elk": { "type": "http", "url": "https://elk-mcp.example.com/mcp",
  "headers": { "Authorization": "Bearer ${ELK_MCP_TOKEN}" } } } }
```

### cc-switch

新增 MCP，类型选 `http`，URL 填 `https://elk-mcp.example.com/mcp`，headers 填 `{"Authorization": "Bearer ${ELK_MCP_TOKEN}"}`，再同步到 Claude Code 或 Codex。

### Codex CLI（`~/.codex/config.toml`，Windows 在 `%USERPROFILE%\.codex\config.toml`）

```toml
[mcp_servers.elk]
url = "https://elk-mcp.example.com/mcp"
bearer_token_env_var = "ELK_MCP_TOKEN"
```

### Cursor（`~/.cursor/mcp.json`，Windows 在 `%USERPROFILE%\.cursor\mcp.json`）

```json
{ "mcpServers": { "elk": { "url": "https://elk-mcp.example.com/mcp",
  "headers": { "Authorization": "Bearer ${env:ELK_MCP_TOKEN}" } } } }
```

### Claude Desktop（macOS / Windows，需要 Node.js）

配置文件位置：macOS 在 `~/Library/Application Support/Claude/claude_desktop_config.json`，Windows 在 `%APPDATA%\Claude\claude_desktop_config.json`。

```json
{ "mcpServers": { "elk": { "command": "npx",
  "args": ["-y", "mcp-remote", "https://elk-mcp.example.com/mcp", "--header", "Authorization:${AUTH}"],
  "env": { "AUTH": "Bearer elk_xxx" } } } }
```

`Authorization:${AUTH}` 冒号两边不要留空格，否则 Windows 上参数会被拆开。

## 4. GitLab 仓库同步与服务端 GitNexus

服务端可以定时从 GitLab（包括自建实例）同步仓库，让 `code_*` 随时有代码可用。成员通过 `gitnexus-remote` 直接查询服务端预建的调用链索引，**成员电脑上不需要 clone 任何仓库**。

```
GitLab API ──列出令牌有权限的项目──▶ 部分 clone / fetch 到 /repos ──▶ code_locate / code_services
                                          └─(可选) 预建 prod 分支 GitNexus 索引 ──▶ /gitnexus/mcp ──▶ 成员的 gitnexus-remote
```

### 配置

1. **选择认证方式**，在 `.env` 中填写对应的凭据（各方式的完整写法见 `.env.example`）：

   GitLab 的 API（用来列出项目）只接受令牌或账号密码；**SSH 只能用来拉代码**。所以认证分两部分：API 凭据，以及拉代码的协议。

   | 方式 | `.env` 配置 | 说明 |
   |---|---|---|
   | **自动检测**（什么都不填） | — | API：读取本机 git 凭据管理器里已保存的该 GitLab 账号（macOS 钥匙串、Windows 凭据管理器、Linux store/cache），像令牌的按令牌验证，否则按密码验证。拉代码：**先试 SSH**（沿用本机 `~/.ssh` 配置和 ssh-agent），不通再用 HTTPS。适合原生部署在自己电脑上、并且以前用 git 登录过 GitLab 的情况 |
   | **访问令牌**（推荐） | `ELK_GITLAB_TOKEN` | 个人、组或项目令牌都可以，权限选 `read_api` + `read_repository`；可设有效期，随时吊销 |
   | **账号密码** | `ELK_GITLAB_USERNAME` + `ELK_GITLAB_PASSWORD` | GitLab API 不接受密码直接访问，服务会先用 OAuth 密码模式换取临时令牌，过期前自动续期。**账号开启了双因素认证、或只能通过 SSO 登录时不可用**。较新版本的 GitLab 可能关闭了密码授权，或要求提供 OAuth 应用（`ELK_GITLAB_CLIENT_ID/SECRET`），无法满足时，会提示改用令牌 |
   | **OAuth 令牌** | `ELK_GITLAB_AUTH=oauth` + `ELK_GITLAB_TOKEN` | 适合已有统一签发令牌的系统；令牌过期需要外部更新 |

   - **拉取协议** `ELK_GITLAB_GIT_PROTOCOL`：默认 `auto`，**SSH 优先**，不通再用 HTTPS；也可以固定为 `ssh` 或 `https`。优先 SSH 的原因：
     - 密钥不会过期，改密码也不影响。
     - 不受双因素认证、SSO，以及管理员关闭「HTTPS 密码拉取」的影响。
     - 程序里不需要接触明文密码。

     常见的失败原因是公司网络封了 22 端口，这时会自动改用 HTTPS。容器里要用 SSH 时，需要设置 `ELK_GITLAB_SSH_KEY`：把私钥放在 `config/` 下，属主改为 10001，权限设为 600。切换协议后，已同步仓库的 origin 会自动改写。
   - **只读承诺**：自动检测只读取凭据管理器和 `~/.ssh`，不做任何修改。访问 GitLab 时，git 的凭据管理器调用被关闭，改由程序注入凭据，所以认证失败时 git 也不会删除你保存的账号（git 默认会删）。检测过程不会弹出登录或授权窗口。
   - **Docker 部署**：容器里看不到宿主机的钥匙串和 `~/.ssh`，自动检测一般找不到凭据，请用令牌或账号密码显式配置。
   - **凭据放在文件里**：每个凭据变量都可以改成 `<变量>_FILE` 指向一个文件，兼容 Docker secrets。
2. **填写同步范围等其他选项**（可选）：
   ```ini
   ELK_GITLAB_URL=https://gitlab.example.com
   ELK_GITLAB_GROUPS=backend          # 只同步这些组（含子组）
   ELK_REPO_SYNC_INDEX=prod           # 同步后预建 prod 分支索引
   ```
3. **验证凭据**：`--check` 会验证 API 凭据，并**分别实测 SSH 和 HTTPS 两种拉取方式**，报告各自结果以及同步时会选用哪一种：
   ```bash
   docker compose run --rm elk-mcp python /app/scripts/elk.py repo-sync --check
   ```
   原生部署时执行 `python3 scripts/elk.py --env-file deploy/.env repo-sync --check`。
4. **启动**：在部署目录执行 `./docker-up.sh`。服务启动约 15 秒后开始第一次同步，之后每 6 小时同步一次。

### 同步规则

| 情况 | 处理方式 |
|---|---|
| 同步范围 | 令牌账号是成员的全部项目，或 `ELK_GITLAB_GROUPS` 指定的组；自动跳过归档项目、空仓库，以及 `ELK_GITLAB_EXCLUDE` 命中的项目 |
| 拉取方式 | 部分 clone（`--filter=blob:none`）：只下载提交和目录结构，文件内容用到时才下载，几十个仓库也只占很少的空间 |
| 目录命名 | 目录名用项目的 `path`；不同组下有同名项目时，改用 `组_子组_项目` |
| 本脚本 clone 的仓库 | 每次同步都强制对齐到远程默认分支 |
| `/repos` 下已有的同一仓库 | 只执行 fetch，不改动其工作区 |
| 已无权限或已删除的项目 | 只在状态中标记，**不自动删除**，需要时手动删除目录 |
| 凭据安全 | 令牌、密码和换来的临时令牌只存在于服务进程的内存里。通过环境变量传给 git，只发给 `ELK_GITLAB_URL` 这个地址；不写入 `.git/config` 和 remote URL，也不出现在命令行参数和日志中。换令牌失败后，5 分钟内不会重试，避免在 GitLab 连不上时反复卡住 |

### 预建索引

- `ELK_REPO_SYNC_INDEX=prod` 会在每次同步后，**逐个**为仓库的 prod 分支（master/main）构建或增量更新 GitNexus 索引。逐个进行是为了不压垮机器；已是最新的索引会跳过。
- 每个仓库的索引约占 0.5G，首次构建每个需要几十秒到几分钟。仓库很多时，可以用 `ELK_REPO_SYNC_INDEX_REPOS` 只为核心服务建索引。其余仓库在成员第一次调用 `code_prepare` 时再按需构建。
- **自动保持最新**：服务每 30 分钟（`ELK_CODE_REFRESH_INTERVAL`，0 关闭）以及每次仓库同步结束后，会把缓存里已有的分支 worktree（即近期有人 `code_prepare` 过的仓库/分支）fetch 并推进到远程最新提交，再逐个增量更新 GitNexus 索引。按 commit 的副本、30 分钟内正在使用的副本和索引构建中的副本会跳过；刷新不算“使用”，长期没人用的副本仍会按闲置规则清理。
- 服务端的 GitNexus 为**只读**：`rename`、`group_sync` 等会改写代码或数据的工具会被拒绝。

### 按需 clone

成员调用 `code_locate` / `code_prepare` 时传了 `repo`，传 `group/项目` 完整路径时会先按 origin 匹配代码目录里的已有仓库，匹配到就直接使用。代码目录里确实没有这个仓库时，服务会用同步的凭据在 GitLab 上按名称查找（项目名或 `group/项目` 完整路径），**同步范围内唯一匹配**时在后台 clone，不用等下一次定时同步，也不阻塞本次调用：本次返回“已开始后台 clone，稍后再调用”，`code_prepare` 触发的 clone 完成后会在后台接着准备 worktree 并开始建索引，稍后再调用通常就能直接使用。进行中和失败的按需 clone 会显示在 `code_repos` 里，失败只报告一次，下次调用会重试。拉取协议、排除规则、目录命名和清单都与定时同步一致，所以不会扩大源码可见范围，普通成员也可以使用。重名项目会提示传完整路径；定时同步正在进行时，后台 clone 会排在同步之后。

### ⚠️ 源码可见范围

同步下来的代码，**所有有 `code` 权限的成员都能通过 `code_locate` 和 `gitnexus-remote` 看到**，即使这个人在 GitLab 上本来没有该仓库的权限。

所以团队共享时**不要用个人账号的令牌**，也不要依赖「自动检测」读取你本机保存的个人账号。建议新建一个专门的服务账号（比如 `elk-bot`），只把它加入团队需要排查的项目组，再用它的令牌；或者用 `ELK_GITLAB_GROUPS` 限定同步范围。对不应接触源码的成员，在 `tokens.json` 中设置 `"code": false`。

### 运维

| 事项 | 命令 |
|---|---|
| 查看同步状态 | 在客户端让模型调用 `code_repos`；或执行 `docker compose exec elk-mcp python /app/scripts/elk.py repo-sync --status` |
| 立即同步 | 管理员调用 `code_repos` 并传入 `sync=true`；或执行 `docker compose exec elk-mcp python /app/scripts/elk.py repo-sync` |
| 验证凭据 | `docker compose exec elk-mcp python /app/scripts/elk.py repo-sync --check` |
| 预览同步范围 | `docker compose exec elk-mcp python /app/scripts/elk.py repo-sync --dry-run` |
| 同步日志 | 容器内 `/data/cache/repo-sync/sync.log`；GitNexus 服务日志在 `/data/cache/gitnexus-mcp.log` |
| 原生部署 | `python3 scripts/elk.py --env-file deploy/.env repo-sync`；定时同步由 `mcp_http.py` 内置，不需要另配 cron |

## 5. 安全要点

- **必须走 HTTPS**（或只在 VPN / 内网中开放）。token 是 Bearer 凭据，明文 HTTP 下可以被嗅探；内网通过 `ELK_HTTP_PUBLISH=8765` 直连时若开启了管理控制台，请同步评估明文风险或用 `ELK_HTTP_ADMIN_UI=0` 关闭 `/admin`。
- **管理控制台安全边界**：`/admin` 写接口要求请求 `Origin` 精确匹配允许列表：优先读取 `ELK_HTTP_ADMIN_ORIGIN`（或 `http.admin_origin`），其次 `ELK_DOMAIN`（推导 `https://<ELK_DOMAIN>`），未显式配置时按回环监听或 Docker `ELK_HTTP_PUBLISH`（含探测到的宿主机 IP）自动推导；其他未配置的非回环监听写接口一律 403。置于反向代理后请显式配置 `ELK_HTTP_TRUSTED_PROXIES`（IP/CIDR 逗号分隔），并确保反代覆盖客户端入站 `X-Real-IP` / `X-Forwarded-For` 以保证按真实来源限流。
- 生产环境建议在 Kibana 中**单独建一个只读账号**，并配置 `max_size`。服务端的 `prod` 开关防的是误用，不能代替 ES 侧的权限控制。
- `.env`、`config/envs.json`、`config/tokens.json` 已加入 `.gitignore`；`.dockerignore` 保证它们不会进入构建上下文，部署包里也不含这些文件。
- 成员离职时，删除 `ELK_HTTP_TOKENS` 中对应的项并运行 `./docker-up.sh`；用 `tokens.json` 时删除对应的行即可立即生效。

## 6. 运维

| 事项 | 命令 |
|---|---|
| 看日志（每次工具调用一行：成员、工具、环境、耗时） | `docker compose logs -f elk-mcp`、`journalctl -u elk-mcp -f`，或 Windows 上的 `deploy\data\elk-mcp.log` |
| 结构化调用日志 | 容器内 `/data/cache/mcp.log`（不含参数值和日志内容） |
| 启停与状态（Docker） | 部署目录中 `./docker-up.sh status`、`logs`、`down`，Windows 用 `docker-up.ps1` 加同样的参数 |
| 升级 | 源码仓库 `deploy/build-image.sh` 构建新镜像，服务器部署目录 `./docker-up.sh --load <镜像包>` 或 `--image <新标签>`，见第 1 节；成员侧无需任何改动 |
| 服务端自检 | 用 admin token 调用 `elk_doctor`，或 `docker compose exec elk-mcp python /app/scripts/elk.py doctor` |
| 客户端连不上 | 先用 `curl https://<域名>/healthz` 确认服务可达，再检查 MCP 的 token 和路径，用 `claude mcp list` 查看具体报错 |
