# Docker 部署配置优化与历史索引兼容方案

> 适用分支：`feature/admin-web-console`（目标兼容旧版 Linux Docker 部署，如历史提交 `f1e1542` 及之后版本）
> 状态：已实施；已验证 Linux/arm64 容器、历史命名卷复制和旧管理员 token。Windows、代表性大仓资源峰值及生产反代证书仍待验收。

---

## 1. 背景与核心目标

在新增管理员 Web 控制台（`scripts/ui/`）及部署架构演进（源码构建镜像 + 独立部署目录 + `gitnexus-install` 工具卷）后，Linux 生产服务器升级面临三类实际诉求：

1. **历史仓库与索引零重复下载、零重建**：旧版在 Linux 服务器通过 Docker 部署，已有大量 GitLab 仓库（`/repos`）与 GitNexus 索引（`/data/cache/worktrees`、`/data/gitnexus`），升级不能因默认卷名或工具版本判定变化而重新拉代码或重建索引。
2. **容器安全加固与资源护栏**：补充只读根文件系统、最小 Linux capabilities 与可配置内存/进程上限，防止 `gitnexus analyze` 异常拖垮宿主机，同时保持现有接入方式（内置 Caddy `--profile tls`、外部 Nginx、内网直连）完全兼容。
3. **平滑迁移与本地开发体验**：既支持默认零拷贝原地复用旧卷，也提供离线安全迁移脚本支持将旧卷迁至标准卷 `elk-mcp_*` 或宿主机大磁盘目录，并为本地前端开发提供不进入生产部署包的热挂载覆写。

---

## 2. 架构决策：保持单应用容器，不拆前后端双容器

**结论**：保持现有 `gitnexus-install`（安装候选）+ `gitnexus-activate`（用应用镜像校验并切换）+ `elk-mcp`（单应用容器）+ 可选 `caddy`（`--profile tls`）拓扑，不单独拆出前端 Nginx/静态容器。

| 评估维度 | 当前单容器 (`elk-mcp`) | 拆成前端 + 后台双容器 |
| :--- | :--- | :--- |
| 前端体量与构建 | `scripts/ui/` 共 14 个原生文件约 120 KB，零构建、零 npm 依赖 | 独立 Nginx/Caddy 容器镜像与常驻内存开销远大于 120 KB 静态资源 |
| 同源与安全控制 | `/admin` 与 `/api/admin/*` 天然同源，CSP、`ELK_HTTP_ADMIN_UI=0` 与写接口同源校验闭环 | 分端口引入 CORS 与 Origin 复杂性；套反代又与现有 `caddy` 重叠 |
| 发布一致性 | 前后端同镜像原子发布，零版本错配 | 双镜像易出现前端与后端 API 版本不一致，离线包分发更复杂 |
| 并发与性能 | 内部管理员低频使用，Python 直接返回 120 KB 无压力；`--profile tls` 时 Caddy 已带 `encode gzip` | 无可感知收益 |

> 仅当未来前端引入 React/Vue + Vite 构建链或需独立团队发版时，再考虑通过 Dockerfile 多阶段构建或独立静态托管演进。

---

## 3. 旧版 Linux Docker 历史索引兼容根因分析

对比历史提交 `f1e1542`（旧版 `deploy/Dockerfile`、`deploy/docker-compose.yml`）与当前分支 `HEAD`：

1. **历史默认配置与现版使用相同的容器路径和 UID**：
   - 容器用户均固定为 `uid 10001 (elk)`；
   - 数据路径均固定为 `ELK_CODE_CACHE=/data/cache`、`ELK_CODE_ROOT=/repos`、`GITNEXUS_HOME=/data/gitnexus`；
   - 因此 `registry.json` 与 git worktree `.git` 指针中的容器内绝对路径（`/data/cache/worktrees/...`、`/repos/...`）具有原地复用的路径基础；实际可读性按 §7 验收。
2. **升级时需分别判断卷挂载和工具安装**：
   - **卷挂载（Compose 项目名与卷名前缀变化）**：旧版 compose 未声明 `name:`，在 `deploy/` 下运行时生成 `deploy_elk-data`、`deploy_elk-repos`；新版固定 `name: elk-mcp`，直接启动会新建空白的 `elk-mcp_elk-data`、`elk-mcp_elk-repos`，导致旧卷未被挂载。
   - **工具安装（运行时版本变化）**：当前 `deploy/docker-compose.yml` 第 42 行使用 `want="$GITNEXUS_VERSION $(node --version)"`，只要 `node:22-bookworm` 镜像更新了 Node 补丁版本号（如 `v22.13.0` → `v22.14.0`），就会触发重新 `npm install -g gitnexus`。安装器写入 /tools；历史索引存于 /data，是否需要重建须用已有索引查询验证。
3. **旧 `.env` 升级到管理控制台的隐性兼容点**：
   - 旧版 `.env` 未配置 `ELK_HTTP_ADMIN_ORIGIN` 与 `ELK_HTTP_TRUSTED_PROXIES`。在非回环监听且未配 `ELK_DOMAIN` 时，管理控制台写接口会默认 fail-closed 返回 `403`；`--profile tls` 未配可信代理时所有经 Caddy 接入的客户端共用同一限流 IP。
   - `deploy/docker-up.sh` 与 `deploy/docker-up.ps1` 的 `wait_healthy` 仍硬编码 `http://127.0.0.1:...`，在 `ELK_HTTP_CERT` 直连 HTTPS 时会等待超时。

---

## 4. 详细优化设计

### 4.1 零拷贝自动检测并复用旧版数据卷（`deploy/docker-up.sh` & `deploy/docker-up.ps1`）

在 `cmd_up` 执行 `prepare_dirs` 之前新增旧卷探测逻辑 `detect_legacy_volumes()`：

先解析环境与 `.env` 的实际配置，列出 `/data`、`/repos` 的来源和目标。显式指定项目名或挂载时尊重该选择；只指定一侧时显示另一侧的解析结果，如与历史部署不一致则停止。自动判断如下。

| 发现的存储 | 启动行为 |
| --- | --- |
| 无历史卷、标准卷或历史容器挂载记录 | 按全新部署初始化 |
| 已有完整标准卷对，来源与当前部署吻合 | 沿用标准卷 |
| 唯一完整旧卷对、标准卷均不存在 | 通过旧容器挂载记录或 Compose 项目和卷标签确认同属该部署，再写入项目名并打印实际映射 |
| 单侧缺卷、标准卷仅存在一个、多个候选、历史绑定目录与卷混用或归属无法确认 | 停止自动选择，列出两侧挂载，请管理员显式指定。保留原配置，不创建缺失卷 |

卷名后缀仅用于发现候选。确认项目归属时一并检查现存服务及端口，避免以旧项目名操作另一套服务。

- **同步修复与提示**：
  - `wait_healthy` 与 `Dockerfile` `HEALTHCHECK` 对齐：检测 `ELK_HTTP_CERT` 自动切换 `https://`（跳过本机证书域名校验）；
  - 启动就绪后，检测若 `ELK_HTTP_PUBLISH` 非回环（如 `8765` 或 `0.0.0.0:8765`）且未配置 `ELK_HTTP_ADMIN_ORIGIN` 与 `ELK_DOMAIN`，打印管理控制台只读降级提示及配置示例；若启用 `COMPOSE_PROFILES=tls` 且未配 `ELK_HTTP_TRUSTED_PROXIES`，打印反代限流配置提醒。

---

### 4.2 新增安全离线迁移脚本：`deploy/docker-migrate.sh`

同步打入 `deploy/build-image.sh` 生成的部署包（`chmod 755`），用于将已有 Docker 卷安全搬迁到新标准卷或宿主机指定大磁盘目录。

#### 支持的迁移模式
1. **旧项目命名卷 → 新项目标准卷**（摆脱 `COMPOSE_PROJECT_NAME=deploy` 历史包袱）：
   ```bash
   sudo ./docker-migrate.sh --from-project deploy --to-project elk-mcp [--include-caddy] [--update-env] [--dry-run]
   ```
2. **Docker 命名卷 → 宿主机目录**（解决 `/var/lib/docker` 系统盘空间不足）：
   ```bash
   sudo ./docker-migrate.sh --from-project deploy --to-dir /srv/elk-mcp [--include-caddy] [--update-env] [--dry-run]
   # 分别迁入 /srv/elk-mcp/data 与 /srv/elk-mcp/repos（--include-caddy 时增加 /srv/elk-mcp/caddy）
   ```
3. **可选显式源卷名**：支持 `--from-data-vol <卷>` / `--from-repos-vol <卷>` 覆盖按项目名推导的默认卷名。

#### 迁移流程与失败处理

1. 用 `docker volume inspect` 确认每个源卷已存在；核实两个数据目标各自独立，源目标不重合，宿主机路径互不嵌套。检查源和目标卷、绑定目录均无运行中的使用者。预演只打印映射、容量和配置差异；以只读方式检查源，避免探测时创建缺失卷。
2. 停止原部署并保持停写。使用本机已有的服务镜像，以 root 从只读源复制到全新空目标，保留数字 UID/GID、权限、时间戳及链接。目标非空即停止，重试另选空目标。使用可分别取得两端退出状态的复制流程；读取、写入或空间不足任一失败都应退出，保留源卷及原配置。
3. 比对源目标相对路径、类型、文件大小、校验和、链接目标及权限归属。检查数据中的 worktree 和登记表（以源端实际内容为准）；仓库卷根目录本身就是容器的 `/repos`。可选 Caddy 卷也按源文件的实际属主验收。
4. 用候选挂载以 UID 10001 验证历史 worktree 的 HEAD 和已有索引查询（见 §7）。仅在核验通过且指定 `--update-env` 时备份原配置，保留其权限并原子更新：卷到卷更新项目名并核实挂载解析；卷到目录更新数据、仓库及选中的 Caddy 目录。保留源数据直到完成回滚演练。新环境恢复写入后，回切前需另行处理新增数据。

---

### 4.3 GitNexus 工具缓存与升级回退

默认按目标 GitNexus 版本、完整 Node 版本及目标架构判断缓存。兼容旧标记，另用工具卷内的 Node 核实实际版本和架构。补丁版本升级时更新卷内运行时；只有版本匹配且工具可运行时才跳过。显式 `ELK_SKIP_GITNEXUS_INSTALL=1` 表示沿用已有工具，打印实际版本并校验，缺失或不可用时报错。Compose 须将开关传给安装服务，覆盖一键脚本和直接 `compose up` 两种入口。

将候选安装到独立目录，在实际应用镜像中验证版本并用临时小仓库完成索引。通过后切换当前版本，保留上一版直到应用健康且旧索引查询成功。安装、验证或切换中断后，重跑应能恢复已验证版本；失败时保留诊断信息。Shell 与 PowerShell 均只在工具变更且应用仍是升级前运行的同一容器时执行额外重启。

---

### 4.4 容器安全加固与可配置资源护栏

#### `Dockerfile` 与 `.dockerignore`
- **`Dockerfile`**：
  - 增加 `WORKDIR /app`；
  - `ENV` 增加：
    ```dockerfile
    XDG_CACHE_HOME=/tmp/cache \
    XDG_CONFIG_HOME=/tmp/config
    ```
    将 `git` / `node` 等子进程可能产生的隐藏缓存重定向到可写 `/tmp`，同时保留 `/home/elk/.ssh` 供用户只读挂载 deploy key，互不冲突。
- **`.dockerignore`**：
  - 补充排除 `**/.DS_Store`、`**/*.pyo`。

#### `deploy/docker-compose.yml`
- **`elk-mcp`**：
  ```yaml
  read_only: true
  tmpfs:
    - /tmp:rw,nosuid,nodev,size=256m
  security_opt:
    - no-new-privileges:true
  cap_drop:
    - ALL
  # 以下为压测候选值；生产默认值待 §7 验收后确定
  mem_limit: ${ELK_MEM_LIMIT:-4g}
  pids_limit: ${ELK_PIDS_LIMIT:-512}
  ```
  > 注：`/tmp` 故意不加 `noexec`，避免 Node/tree-sitter 或 git 临时可执行/共享库文件在部分 Linux 发行版异常。
- **`caddy`**（`--profile tls`）：
  ```yaml
  read_only: true
  tmpfs:
    - /tmp:rw,nosuid,nodev,size=64m
    - /config:rw,nosuid,nodev,size=64m
  security_opt:
    - no-new-privileges:true
  cap_drop:
    - ALL
  cap_add:
    - NET_BIND_SERVICE
  mem_limit: 256m
  pids_limit: 128
  ```
- **`gitnexus-install`**：
  ```yaml
  security_opt:
    - no-new-privileges:true
  mem_limit: ${ELK_INSTALL_MEM_LIMIT:-2g}
  ```
  > 注：`gitnexus-install` 以 root 向数据卷安装 npm 包，不强加 `cap_drop: ALL`，避免部分卷挂载/文件属主操作报 `EPERM`。

---

### 4.5 本地前端热调试覆写与文档同步

- **新增 `deploy/docker-compose.dev.yml`**（不加入 `deploy/build-image.sh` 生产部署包）：
  ```yaml
  # 本地联调前端页面热更新（无需重建镜像，不用于生产部署）：
  #   docker compose -f deploy/docker-compose.yml -f deploy/docker-compose.dev.yml up -d
  services:
    elk-mcp:
      volumes:
        - ../scripts/ui:/app/scripts/ui:ro
  ```
- **更新 `deploy/build-image.sh`**：将 `deploy/docker-migrate.sh` 纳入部署包并 `chmod 755`，确认不打包 `deploy/docker-compose.dev.yml`。
- **更新 `deploy/.env.example` 与 `deploy/README.md`**：
  - 补充 `# ELK_MEM_LIMIT=4g`、`# ELK_PIDS_LIMIT=512`、`# ELK_INSTALL_MEM_LIMIT=2g`、`# ELK_SKIP_GITNEXUS_INSTALL=0`；
  - 补充旧版 Linux Docker 无缝升级说明、自动复用旧卷规则、`docker-migrate.sh` 使用示例、`--profile tls` 可信代理提醒及 `docker-compose.dev.yml` 开发用法。

---

## 5. 变更文件清单

| 文件 | 变更类型 | 说明 |
| :--- | :--- | :--- |
| `Dockerfile` | 修改 | 补 `WORKDIR /app`、`XDG_CACHE_HOME`、`XDG_CONFIG_HOME` |
| `.dockerignore` | 修改 | 补忽略 `**/.DS_Store`、`**/*.pyo` |
| `deploy/docker-compose.yml` | 修改 | 安全加固、资源护栏、`gitnexus-install` 完整运行时版本与架构判定与跳过开关 |
| `deploy/docker-compose.dev.yml` | 新增 | 本地前端热挂载覆写（不进生产包） |
| `deploy/docker-up.sh` | 修改 | 旧卷自动检测与复用、HTTPS 健康检查、跳过安装开关、旧 `.env` 安全提示 |
| `deploy/docker-up.ps1` | 修改 | 与 `docker-up.sh` 同步旧卷检测、HTTPS 健康检查、跳过安装开关与提示 |
| `deploy/docker-migrate.sh` | 新增 | 安全离线数据卷迁移脚本（支持卷→卷、卷→宿主机目录、`--dry-run`、停服校验） |
| `deploy/build-image.sh` | 修改 | 将 `docker-migrate.sh` 打入生产部署包 |
| `deploy/.env.example` | 修改 | 补充资源上限、跳过安装开关与 `--profile tls` 反代代理注释 |
| `deploy/README.md` | 修改 | 同步历史索引兼容、数据迁移脚本、安全加固与热调试说明 |
| `tests/test_docker_deploy.py` | 新增 | 覆盖脚本语法、旧卷单/多候选检测、缓存兼容判定、迁移脚本安全护栏与打包清单测试 |

---

## 6. 风险点与应对

| 风险 | 影响 | 应对措施 |
| :--- | :--- | :--- |
| `read_only: true` 导致某工具写 `$HOME` 报错 | `git`/`node`/`gitnexus` 异常退出 | 重定向 `XDG_*` 到 `/tmp`，且验证脚本/冒烟实测 `git clone`、`gitnexus analyze`、`/data/tokens.json` 原子写 |
| 大仓库索引突破候选 `4g` / `512` 上限 | 索引被 OOMKill 或 fork 失败 | 所有上限均通过 `.env`（`ELK_MEM_LIMIT` / `ELK_PIDS_LIMIT`）可一键调大 |
| 迁移中途服务未停导致数据库/索引损坏 | 目标索引不可用 | `docker-migrate.sh` 启动前强制检查运行中容器引用，未停服直接退出，且绝不删除源卷 |
| 多套历史部署共存导致自动选中错误旧卷 | 挂错历史数据 | 仅自动复用归属明确的完整卷对；部分挂载和多候选按 §4.1 处理 |

---

## 7. 分阶段实施与验收

| 阶段 | 交付内容 | 通过条件 |
| --- | --- | --- |
| 一 | Shell 与 PowerShell 的等待逻辑、地址提示 | 分别验证 HTTP、服务端 HTTPS 和 Caddy 终止 TLS；等待逻辑与容器健康状态一致 |
| 二 | 卷识别、离线迁移、工具升级与回退 | 两条历史升级路径均通过下述真实容器验收，并通过失败恢复测试 |
| 三 | 只读根文件系统、资源限制、开发覆写 | 分别验证应用与 Caddy，测量索引峰值后再决定生产限额；开发覆写仅进入本地开发流程 |

**历史数据验收**：用 `f1e1542` 的 Linux Docker 部署创建真实仓库、linked worktree 和可查询索引。记录容器内挂载路径、worktree HEAD、索引标识和一条已知查询的预期结果。分别从独立的同一基线测试原卷复用与停机复制（命名卷、宿主机目录）。验证期间阻止历史仓库重新拉取和索引重建，使用应用用户从同一 worktree 读取原 SHA，通过服务查询原索引并比对结果。最后停止新服务，在停写状态下恢复旧配置和工具版本，重复上述检查。工具安装测试用的临时仓库与历史样本分开。

**自动化与故障测试**：

- 在两个启动入口覆盖全新部署、完整旧卷对、缺一侧卷、标准卷部分存在、多前缀及混合挂载。遇歧义应保留配置且无新增卷。
- 覆盖迁移预演、缺少源卷、挂载占用、非空或重叠目标、源端读错、目标写满和校验失败。检查退出码、原配置和源数据，再从空目标重试。覆盖可选 Caddy 卷和配置更新后的实际挂载。
- 覆盖旧工具标记、Node 补丁更新、架构不匹配、显式跳过且工具缺失、候选验证失败和切换中断。首次启动、新容器重建与原容器升级分别核对重启次数。
- 逐个对 shell 脚本运行语法检查，验证 PowerShell 入口；渲染基础、TLS 与开发 Compose 配置。检查发布包包含迁移脚本且排除开发覆写。运行项目全量测试并记录实际结果。

**容器加固验收**：在只读根文件系统、目标 capabilities 和 tmpfs 配置下验证 HTTP 健康检查、管理页面、token 原子写、只读 SSH key 拉取、历史索引查询及新索引构建。启用 Caddy 后验证 TLS 访问和重启后证书卷复用。选取代表性大仓记录索引时间、容器内存和进程峰值、OOM 或 fork 失败情况；以测量结果决定限额，并记录调大或撤销限额的步骤。
