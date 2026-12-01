# elk-mcp 运维控制台与日志分析工作台设计方案

> 基于当前仓库（`scripts/` 与 `deploy/`）源码梳理。目标是在**保持纯 Python 标准库、零额外后端依赖**的前提下，为团队版 `scripts/mcp_http.py` 提供一套开箱即用的管理员 Web 控制台，一站式覆盖**服务状态、磁盘占用空间、认证管理（含成员 Token 增删改查）、系统诊断、ELK/代码工作台、MCP 调用审计与运维日志**。
>
> 配套离线可交互原型：[prototype.html](./prototype.html)（可直接用浏览器打开体验全部 7 个页面）。

---

## 一、已确认的核心决策

| 决策项 | 结论 | 落地方式 |
| :--- | :--- | :--- |
| **成员 Token 管理** | **支持在线增删改查（CRUD）** | 优先读写可写 `tokens.json`（原子写入 + 按 `mtime` 热生效，无需重启）；保留与环境变量 `ELK_HTTP_TOKENS` 的合并读取（环境变量来源标记为「ENV 只读」）；若宿主机/容器挂载为只读，则自动提示并降级为生成可粘贴 JSON 片段 |
| **目标使用人群** | **主要面向管理员** | `/admin` 页面壳仅返回静态 HTML，所有 `/api/admin/*`（含 `/me`）逐请求从成员 Token 表验证 Bearer 身份及 admin 权限，即使开启 `ELK_HTTP_NO_AUTH` 也拒绝匿名身份；普通成员仍通过 IDE/CLI 连接 `/mcp` 与 `/gitnexus/mcp` |
| **调用审计增强** | **补齐成员维度与代理日志** | 在 `diag.log_call()` 补充写入 `user` 字段（通过线程隔离上下文传递当前成员名），并将 `/gitnexus/mcp` 工具调用同步记录到 `mcp.log`（`tool: "gitnexus:<name>"`） ；具名成员被权限策略拒绝时，在提前返回前写一次调用事件（ts、user、tool、env、ok=false、ms、cat、脱敏 err），不保存业务引用；允许执行的调用沿用完成路径记一次。总览与审计共享同一事件。 |

---

## 二、现有 MCP 代码能力与数据全景

```mermaid
flowchart LR
  subgraph Client["客户端 & 管理员浏览器"]
    MCPClient["Claude Code / Codex / Cursor"]
    AdminUI["管理员 Web 控制台 (/admin)"]
  end

  subgraph Server["scripts/mcp_http.py (Python 标准库, :8765)"]
    Auth["Bearer Token 鉴权<br/>(prod / admin / code / disabled)"]
    MCP["POST /mcp<br/>13 个 MCP 工具"]
    GNProxy["/gitnexus/mcp 代理<br/>(只读拦截 rename/group_sync)"]
    AdminAPI["新增: /api/admin/*<br/>(强制 admin 权限)"]
    Workers["后台线程<br/>repo-sync / worktree-refresh<br/>clone-on-demand / elk-code-gc"]
  end

  subgraph Storage["磁盘存储 (容器内路径)"]
    Repos["/repos<br/>ELK_CODE_ROOT<br/>部分 clone 仓库 + manifest"]
    Cache["/data/cache<br/>worktrees(最大头) / index / lease<br/>mcp.log / gc.log / sync.log"]
    GNHome["/data/gitnexus<br/>registry.json"]
    GNTools["/opt/gitnexus (ro)<br/>node + gitnexus (~300MB)"]
    Config["/data/tokens.json (可写)<br/>/config (证书/envs.json)"]
  end

  subgraph Upstream["外部依赖"]
    ELK["Kibana / Elasticsearch<br/>(dev / test / stag / prod)"]
    GitLab["GitLab API & Git<br/>(Token / OAuth / Password / SSH)"]
    GNProc["托管 GitNexus MCP<br/>127.0.0.1:8767"]
  end

  MCPClient --> Auth --> MCP & GNProxy
  AdminUI --> Auth --> AdminAPI
  MCP & AdminAPI --> ELK & Repos & Cache & GNHome
  Workers --> GitLab & Repos & Cache
  GNProxy --> GNProc --> GNHome & Cache
```

### 源码层关键事实（决定页面设计与安全边界）

| 维度 | 源码位置 | 真实机制与约束 |
| :--- | :--- | :--- |
| **HTTP 服务与托管子进程** | `scripts/mcp_http.py` | `ThreadingHTTPServer`，无状态 `/mcp`、`/healthz`；`ELK_GITNEXUS_MCP=1` 时拉起本机 `127.0.0.1:8767` GitNexus 进程（退出 5 秒自动重启，日志写 `gitnexus-mcp.log`） |
| **三套认证体系** | `scripts/mcp_http.py`、`scripts/elk_core.py`、`scripts/gitlab_auth.py` | ① 成员 Token（`ELK_HTTP_TOKENS` 静态 + `ELK_HTTP_TOKENS_FILE` 热重载，只存 SHA-256，含 `prod/admin/code/disabled`）；② ELK 凭据（Basic / API Key / None，来源 `env:`/`keychain:`/`inline`）；③ GitLab 凭据（Token / OAuth / 密码换临时令牌 / 本机凭据管理器 + SSH/HTTPS 拉取协议） |
| **磁盘最大消耗源** | `scripts/code_core.py`、`deploy/docker-compose.yml` | `/data/cache/worktrees/` 每个含 GitNexus 索引的仓库约 0.5GB；区分分支 worktree（默认闲置 10 天 GC）与精确 commit worktree（3 天 GC），使用中受 `ELK_CODE_LEASE=1800s` 保护；另有 `.stale-*` 残留目录与 `index/`、`lease/` 孤儿文件 |
| **8 板块系统自检** | `scripts/diag.py` | 配置、配置分层、ELK 连通性与关键字段、依赖工具（git/node/gitnexus）、服务→代码映射覆盖率、缓存与索引健康、MCP 进程与代码版本、近 N 天日志分析（16 类错误 + 自愈 + 慢调用） |
| **13 个 MCP 工具** | `scripts/mcp_server.py` | ELK 类 8 个（`elk_envs/ping/indices/fields/search/trace/agg/query_dsl`）+ 代码类 4 个（`code_services/locate/prepare/repos`）+ 诊断 1 个（`elk_doctor`） |
| **调用审计与运维日志** | `scripts/diag.py`、`scripts/repo_sync.py` | 结构化 JSONL：`mcp.log` + `mcp.log.1`（5MB 轮转，脱敏、不记参数值）；运维文本日志：`repo-sync/sync.log`、`gc.log`、`gitnexus-mcp.log`、`index/<name>.log` |

---

## 三、信息架构与 7 大页面设计

左侧导航按日常运维心智分为 **3 个分组、7 个页面**，顶部固定全局栏展示**当前管理员身份与权限徽章**、**服务在线心跳**与**托管 GitNexus 状态**。

```mermaid
flowchart TD
  Root["elk-mcp 管理员控制台 (/admin)"]
  Root --> G1["运维监控"]
  Root --> G2["配置与安全"]
  Root --> G3["工作台与日志"]

  G1 --> P1["1. 总览与服务状态"]
  G1 --> P2["2. 磁盘与缓存空间"]
  G1 --> P3["3. 系统诊断 (Doctor)"]

  G2 --> P4["4. 认证与权限管理"]

  G3 --> P5["5. ELK 业务日志分析"]
  G3 --> P6["6. 代码映射与堆栈定位"]
  G3 --> P7["7. MCP 调用审计与运维日志"]
```

### 页面 1：总览与服务状态（Overview & Status）
解决「**服务现在健康吗？后台都在跑什么？有没有卡住或报错？**」
- **核心服务与托管进程卡片**：
  - `mcp_http`：监听地址、协议（HTTP/HTTPS）、进程 PID、运行时长、**代码版本状态**（对比 `scripts/*.py` 最新 mtime，提示是否运行旧代码）、禁用工具数（`ELK_HTTP_DISABLED_TOOLS`）。
  - **托管 GitNexus MCP**：开关状态、`127.0.0.1:8767` 在线探活、当前 PID、重启次数、版本与 Node 版本、一键跳往 `gitnexus-mcp.log`。
- **4 个核心 KPI 卡**：
  1. **ELK 环境状态**：已配置环境数 / 非生产已连通数 / 生产保护状态。
  2. **近 24h MCP 调用**：总调用数、成功率、P95 耗时、运行时自愈次数。
  3. **磁盘占用水位**：`worktrees` + `/repos` + 日志总量，及所在分区剩余可用空间（>85% 标黄、>92% 标红）。
  4. **代码与索引就绪度**：已同步仓库数 / 已就绪 GitNexus 索引数 / 构建中与失败数。
- **后台调度器面板（4 张卡片）**：
  - GitLab 仓库同步（`repo-sync`）：上次时间/耗时/结果、下次倒计时、管理员「立即同步」快捷按钮。
  - 分支 Worktree 自动刷新（`worktree-refresh`）：刷新间隔（`ELK_CODE_REFRESH_INTERVAL`）、最近推进与更新数。
  - 按需 Clone 队列（`_ON_DEMAND`）：正在后台 clone 的仓库耗时 + 最近失败任务。
  - 闲置空间 GC（`elk-code-gc`）：分支/精确 commit 闲置阈值、上次执行时间与释放量。
- **最近异常与自愈动态**：摘取 `mcp.log` 最近 10 条失败或自愈记录，点击跳至页面 7。

---

### 页面 2：磁盘与缓存空间（Storage & Cache）
解决「**磁盘为什么涨这么快？哪些 worktree/索引占了最大头？怎么安全释放空间？**」
- **分区水位 + 目录占比条**：
  - 展示 `/data` 与 `/repos` 所在磁盘总容量、已用、可用。
  - 堆叠条拆解 5 大目录：`cache/worktrees`（细分源码体积 vs `.gitnexus` 索引体积）、`/repos` 主仓库、`cache/index + logs`、`/data/gitnexus` 注册表、`/opt/gitnexus` 工具卷。
- **Worktree 与 GitNexus 索引明细表**：
  - 字段：名称（`repo@branch` / `repo@sha10`）、类型标签（分支 / Exact Commit / `.stale` 残留）、当前 Commit、索引状态（`fresh` / `stale` / `building` / `failed` / `missing`）、源码与索引大小、闲置天数 / GC 阈值、租约保护锁（`ELK_CODE_LEASE` 内显示保护状态）。
  - 筛选与排序：默认按总占用降序；支持筛选「仅看超期可清理 / 失败索引 / 残留目录 / 脏 worktree」。
  - 单行操作：查看索引日志（tail `index/<name>.log`）、重建索引（`start_index`）、强制推进到 HEAD、安全删除单个 worktree（复用 `code._remove_worktree`，租约内与构建中禁止误删）。
- **闲置清理（GC）工具栏**：
  - 支持覆盖 `days` / `exact_days`，先点「**预览可释放空间（Dry-Run）**」高亮即将删除的条目与预计释放量，服务端返回短时有效的 `preview_id`（默认 10 分钟过期，绑定阈值与候选清单快照），执行按钮仅在预览后可用且允许管理员取消勾选个别候选。修改阈值即作废预览；确认时展示候选名称、数量和预计释放量。执行时提交 `preview_id` 与确认子集，服务端校验未过期与子集归属，并在删除前逐项加锁复核目录身份、闲置时间、租约和构建状态，返回实际删除、跳过及失败明细。
  - 附带清理项卡片：孤儿运行时文件（`lease/`、`index/`）、GitNexus 注册表悬空项、主仓库失效 worktree 登记。
- **主仓库目录 `/repos` 明细表**：仓库名、GitLab 路径、大小、管理类型（自动同步托管 / 手动 clone / 本地已有 / `stale` 无权限）、上次 fetch 时间。

---

### 页面 3：系统诊断（Doctor & Diagnostics）
解决「**一键体检整个 MCP，区分“能自动修的”和“必须人工改配置的”**」
- **诊断控制栏**：开关 `包含 ELK 连通性与服务映射`、`包含生产环境连通性`（需二次确认且当前管理员有 `prod` 权限）、`日志分析窗口`（1/7/30 天）。
- **汇总横幅**：展示 `FAIL` / `WARN` / `FIXED` / `OK` 计数与总耗时，提供「运行诊断」与「一键执行安全修复（`fix=true`）」按钮。
- **8 大板块健康卡片**（一一对应 `scripts/diag.py`）：
  1. 配置与凭据解析（标出默认环境防 prod 校验结果）
  2. 配置分层体检（拼错变量智能建议、被数组取代的失效平铺变量、冗余配置与可提取全局项）
  3. ELK 连通性与关键字段（逐环境展示版本/延迟、缺失字段清单）
  4. 依赖工具（`git`、`gitnexus`、`node` 版本与 engines 兼容度、缓存目录写权限）
  5. **服务 → 代码映射覆盖率**（覆盖率进度条 + 未映射服务列表 + 一键复制 `ELK_CODE_SERVICE_MAP` 模板 JSON）
  6. 缓存 Worktree 与索引健康（残留/损坏/脏/失败/悬空项明细）
  7. MCP 进程与代码版本（运行中进程 PID 与 `scripts/*.py` 修改时间比对）
  8. 日志错误归类摘要（代码缺陷 `where` 标红置顶）

---

### 页面 4：认证与权限管理（Auth & Access）
采用 **3 个 Tab** 清晰隔离三套认证体系：

- **Tab A：MCP 成员 Token 管理（完整 CRUD）**
  - **查**：直接读取原始 `tokens.json` 并合并 `ELK_HTTP_TOKENS` 原始列表展示（**包含 `disabled: true` 已停用成员**，不直接读跳过停用项的内存 `TOKENS.items`），展示名称、配置来源（`tokens.json 热生效` vs `ELK_HTTP_TOKENS 环境变量·只读`）、SHA-256 指纹（前 8 位）、4 维权限（`prod` / `admin` / `code` / `disabled`）、近 7 天调用次数与最后活跃时间。
  - **增**：弹窗输入成员名 + 勾选权限 → 后端 `secrets.token_urlsafe(32)` 生成 `elk_...` 与 `sha256` → 原子写入可写 `tokens.json`（保留原数组其他项、拒绝重名）→ **一次性展示明文 Token**，并同步生成 Claude Code / Codex / Cursor / CC Switch 4 种客户端接入片段一键复制。
  - **改**：直接切换 `prod / admin / code / disabled` 权限（含自我保护：禁止管理员取消最后一个有效管理员的 `admin` 或停用自己），支持「**轮换 Token**」（重新生成 `elk_...` 并更新 `sha256`，旧 Token 立即失效）。
  - **删**：弹窗显示成员名，取消时不发请求，明确确认后从 `tokens.json` 永久移除（同样禁止删除最后一个有效管理员）。
  - **并发写入与热重载**：单实例部署下，所有成员写接口与热重载共用同一把锁（复用 `TOKENS.lock`）。锁内重读原始文件并合并 ENV 成员，检查重名、只读来源、自停用及最后一名有效管理员，再将新文件写到同目录并原子替换；成功后在锁内**主动替换内存鉴权快照**再返回，失败时保留原文件和有效凭据。热重载检测缓存键升级为 `(st_mtime_ns, st_size, st_ino)`，避免同一秒内连续写入因秒级 `mtime` 精度导致漏刷。多实例共享文件需先建立跨进程写入协调。
  - **只读降级**：若 `ELK_HTTP_TOKENS_FILE` 未配置或文件/目录只读（例如旧版 Docker `/config:ro` 挂载），页面明确提示原因，并将新增/改权限自动降级为「生成可直接粘贴到 `tokens.json` / `.env` 的 JSON 片段」。
  - **全局 HTTP 安全策略卡**：展示 `ELK_HTTP_NO_AUTH`、`ELK_HTTP_DISABLED_TOOLS`、`ELK_HTTP_ALLOWED_ORIGINS`、`ELK_HTTP_MAX_BODY`。

- **Tab B：ELK 环境凭据与分层配置**
  - 环境卡片网格：环境名、别名、Tier、生产保护徽章、模式（ES/Kibana）、URL、默认索引、自动发现的关联索引、脱敏开关、认证方式与凭据来源（绝不输出明文密码）。
  - 快捷动作：单环境 `elk_ping` 测试、展开分层来源明细（`elk_envs verbose=true`）、导出脱敏数组配置（`config-export`）。

- **Tab C：GitLab 仓库认证与传输探测**
  - 展示 GitLab URL、API 认证模式（Token / OAuth / Password 临时令牌 / Auto）、拉取协议（Auto / SSH / HTTPS）、同步组与排除规则、源码可见范围提醒。
  - 「**实测认证与协议（`repo-sync --check`）**」按钮：展示 API 登录账号、SSH 探测结果、HTTPS 探测结果与最终采用协议。

---

### 页面 5：ELK 业务日志分析工作台（ELK Explorer）
把 8 个 `elk_*` 工具整合为轻量级可视化排查工作台：
- **顶部全局查询栏**：环境切换（选生产环境时弹出二次确认并点亮红色提示条，且要求当前管理员具有 `prod` 权限）、索引/关联索引模式（`auto / merge / off`）、时间范围、级别、Service/Host、Lucene Query、慢查询护栏预警与 `allow_slow` 开关。
- **5 个子视图 Tab**：
  1. **明细检索（`elk_search`）**：列表支持列选择、脱敏标记、展开完整堆栈与 `_source` JSON；关联索引命中提示条一键切换/合并；点击 `traceId` 跳转全链路追踪，点击异常堆栈一键带入「页面 6：堆栈源码定位」。
  2. **全链路追踪（`elk_trace`）**：主索引正序时间线 + 自动提取业务 ID（`detectId` / `orderId` 等）跨关联索引追踪结果。
  3. **聚合趋势（`elk_agg`）**：TopN 水平条形图 + 时间趋势柱状/折线图（保留 text→`.keyword` 自愈提示）。
  4. **索引与字段（`elk_indices` + `elk_fields`）**：索引健康/文档数/体积表 + 点击查字段名与类型（高亮 `.keyword` 与 `date`）。
  5. **只读 Query DSL（`elk_query_dsl`）**：JSON 编辑器 + `_search / _count` 切换 + `dsl_guard` 保护规则提示。

---

### 页面 6：代码映射、仓库同步与堆栈定位（Code & GitNexus）
- **Tab A：GitLab 仓库同步与手动 Clone（`code_repos`）**：同步状态与倒计时、立即同步、预览清单（dry-run）、按需 Clone 进行中/失败队列、托管仓库 vs 本地仓库列表、管理员「手动临时 Token Clone」表单（Token 仅内存使用不落盘）。
- **Tab B：服务 ↔ 代码映射（`code_services`）**：完整映射清单 + 「Pod / 服务名实时解析测试器」（展示解析出的 deployment、replicaset、命中仓库/模块与匹配规则）。
- **Tab C：异常堆栈源码定位（`code_locate` + `code_prepare`）**：粘贴或从日志页带入堆栈 → 选择环境与对齐方式（部署时间对齐 / 分支 HEAD）→ 高亮根因 `Caused by` 与带行号源码片段 + 一键触发 `code_prepare` 准备 Worktree 与 GitNexus 索引。

---

### 页面 7：MCP 调用审计与运维日志（MCP Audit & Logs）
- **Tab A：MCP 调用统计与审计（基于 `mcp.log` / `mcp.log.1`）**
  - 时间筛选（24h / 7d / 30d）+ KPI（总调用、失败率、平均/P95 耗时、自愈次数）。
  - 可视化统计：调用量与错误趋势、工具调用排行（含 `gitnexus:*`）、16 类错误分类占比（`diag.CATEGORIES`）、**按成员维度调用量与生产查询审计**、慢调用排行（>20s）与代码缺陷告警（`where`）。
  - 结构化调用明细表：支持按成员 / 工具 / 环境 / 错误类型 / 仅看失败筛选，展开查看参数键名、低敏定位引用（如 `ref_trace_id` / `ref_host`）、脱敏错误与自愈事件。
- **Tab B：管理变更审计（基于独立 `admin_audit.log`）**
  - 独立存储于 `/data/cache/admin_audit.log`（JSONL，独立轮转如 `10MB × 5`，不与 `mcp.log` 混写，避免高频业务查询日志冲掉合规审计记录，也避免干扰 `diag.check_logs()` 统计口径）。
  - 记录授权、撤权、轮换、删除成员、GC 执行、手动同步、Doctor 修复等操作的操作者、时间、动作、目标、权限前后差异、结果（含拒绝记录）及关联任务 ID，绝不记录任何明文凭据。
- **Tab C：服务端运维日志查看器**
  - 白名单切换查看：`repo-sync/sync.log`、`gc.log`、`gitnexus-mcp.log`、`index/<name>.log`（下拉选具体索引任务），支持最后 N 行、关键词过滤、自动刷新与导出片段。

---

## 四、技术架构与后端 API 映射

为严格遵守项目「**纯 Python 标准库、零前端打包依赖、Docker 镜像极简**」约束：
- **前端**：原生 HTML + CSS + Vanilla JS（放置于 `scripts/ui/`），随 `COPY scripts/ /app/scripts/` 直接打包进镜像，不引入 Node/Webpack/Vite。
- **动态内容渲染**：成员名、日志、错误详情、堆栈与源码均通过 `textContent` 创建文本节点。高亮通过创建元素并设置其文本实现，模板与事件处理器仅使用固定代码。
- **浏览器同源校验与安全头**：
  - 管理页面仅使用配置的公开 Origin（scheme、主机、有效端口）作为同源基准：优先读 `ELK_HTTP_ADMIN_ORIGIN`，未配置时允许由 `ELK_DOMAIN` 推导 `https://<ELK_DOMAIN>`；仅回环直连可默认使用监听协议、回环地址与端口。非回环监听且两者皆未配时，管理 GET 只读可看、所有管理写接口返回 403 并在页面顶部明确提示配置方法。管理写接口要求 Origin 精确匹配，缺失、null 或不匹配均返回 403；MCP 的跨域白名单单独生效。直连时用连接对端 IP 限流；仅对来自显式可信代理地址段（`ELK_HTTP_TRUSTED_PROXIES`）、且由代理覆盖客户端转发头的请求，使用代理提供的客户端地址；缺少可信地址回退到连接对端。Host 和转发头均不能扩大允许的 Origin。
  - `/admin` 静态页返回 `Content-Security-Policy: default-src 'self'; script-src 'self'; style-src 'self'; object-src 'none'; frame-ancestors 'none'` 与 `X-Content-Type-Options: nosniff`；`/api/admin/*` 统一返回 `Cache-Control: no-store`。
  - 管理员 Token 仅存页面内存或 `sessionStorage`（不落 `localStorage`），关闭标签页自动清零；`/api/admin/*` 的 401 鉴权失败增加按客户端 IP 的轻量速率限制（如 1 分钟内失败超 10 次短暂封禁 60 秒）防爆破。
- **后端**：新增 `scripts/admin_api.py` 封装全部管理接口与状态聚合，在 `scripts/mcp_http.py` 中挂载 `/admin` 与 `/api/admin/*`（可通过 `ELK_HTTP_ADMIN_UI` 开关控制，默认启用）。
- **Docker 存储兼容**：保持 `./config:ro` 只读不动；Docker 默认将 `ELK_HTTP_TOKENS_FILE` 指向 `/data/tokens.json`（权限 `0600`，首次写入自动创建），持久化在 `/data` 卷中；同时若检测到旧路径 `/config/tokens.json` 存在则保留兼容读取（作为只读基线合并，页面提示可迁移），保证升级零中断。

### API 清单

| 路径 | 方法 | 权限 | 返回码 / 复用模块与核心逻辑 |
| :--- | :--- | :--- | :--- |
| `/admin`、`/admin/*` | GET | 公开（空壳静态资源） | `200`；托管 `scripts/ui/` 静态文件，附 CSP 安全头，不含任何业务或配置数据 |
| `/api/admin/me` | GET | 具名 admin | `200`；返回当前成员 `name/prod/admin/code`、是否可写 `tokens_file`、服务版本 |
| `/api/admin/overview` | GET | admin | `200`；读取轻量状态与后台快照（首屏不阻塞扫描），汇总 uptime、代码版本、GitNexus 进程健康、4 后台调度状态、磁盘水位与 24h 调用摘要 |
| `/api/admin/storage` | GET | admin | `200`；返回磁盘与 `worktrees/`、`/repos` 快照（含采集时间与覆盖状态）；`refresh=1` 时触发单实例后台刷新 |
| `/api/admin/storage/gc` | POST | admin | `dry_run=true` 返回 `200`（生成 10 分钟有效的 `preview_id`，绑定阈值与候选快照）；执行清理提交 `preview_id` 与确认子集返回 `202` + 任务 ID（校验有效期与子集归属，删除前逐项加锁复核目录身份/闲置/租约/构建状态，复用 `code_core`） |
| `/api/admin/storage/worktree` | DELETE | admin | `200`；加锁安全删除单个 worktree（复用 `_remove_worktree` / `remove_stale_dir`，租约/构建中保护），写入 `admin_audit.log` |
| `/api/admin/storage/index` | POST | admin | `202` + 任务 ID；为指定已有 worktree 触发后台重建索引（复用 `code_core.start_index`，合并同类进行中任务） |
| `/api/admin/code/prepare` | POST | admin | `202` + 任务 ID；为已有仓库准备指定环境/分支/提交的 worktree 与 GitNexus 索引（不含 `git_url`，合并同类进行中任务并记审计） |
| `/api/admin/repos/clone` | POST | admin | `202` + 任务 ID；管理员手动 `git_url` + 临时 `access_token` clone 并可选准备索引（`access_token` 仅内存传递绝不落盘，失败重试须重新输入 token） |
| `/api/admin/repos/sync` | POST | admin | `202` + 任务 ID；触发 GitLab 仓库同步（复用 `repo_sync._RUN_LOCK` 与定时同步互斥合并，写入 `admin_audit.log`） |
| `/api/admin/doctor` | POST | admin | `202` + 任务 ID；后台运行 `diag.py` 全部 8 个 `check_*`（结构化 JSON 结果与可选 `fix=true` 安全修复） |
| `/api/admin/tasks` | GET | admin | `200`；列出最近后台任务（排队/运行/成功/失败、关联日志与提交者） |
| `/api/admin/tasks/<id>` | GET | admin | `200`；回查单个任务进度、结果、失败原因与关联日志 |
| `/api/admin/tokens` | GET / POST | admin | `200`；`GET` 读取原始 `tokens.json` + `ELK_HTTP_TOKENS` 合并视图（含 `disabled` 成员及 7d 统计）；`POST` 加锁原子写入并即时刷新内存快照，一次性返回明文与客户端配置，记入 `admin_audit.log` |
| `/api/admin/tokens/<name>` | PATCH / DELETE | admin | `200`；PATCH 携带成员列表返回的 `version` 修改权限或轮换 Token（缺失返回 428，已过期返回 409）；DELETE 可携带版本核对后删除成员（保护最后一名有效管理员，即时刷新内存快照并记入 `admin_audit.log`） |
| `/api/admin/envs` | GET | admin | `200`；复用 `elk_core.load_config()` 返回脱敏环境列表、`_layers` 来源与关联索引 |
| `/api/admin/envs/export` | GET | admin | `200`；复用 `diag.export_array()` 返回脱敏数组配置 |
| `/api/admin/gitlab/check` | POST | admin | `200`（带超时保护）；复用 `repo_sync.check_all()` 返回结构化 API + SSH/HTTPS 探测结果 |
| `/api/admin/logs/calls` | GET | admin | `200`；解析 `mcp.log` + `mcp.log.1`，返回汇总 KPI、趋势桶、分类统计、成员审计与分页明细，并附请求窗口、最早和最晚可读记录时间及覆盖状态。轮转导致窗口起点无法核实时，各页面的调用量、成功率和 P95 均标注「仅统计现存日志」；空文件显示「暂无可用记录」 |
| `/api/admin/logs/audit` | GET | admin | `200`；分页读取独立 `admin_audit.log` 管理变更审计记录（支持按操作者、动作、时间范围筛选） |
| `/api/admin/logs/file` | GET | admin | `200`；白名单读取 `sync.log` / `gc.log` / `gitnexus-mcp.log` / `index/*.log` 尾行与搜索 |
| `/api/admin/tool` | POST | admin | `200`；先按下述工具与参数白名单校验，再执行 `restrict` 改写后的请求及既有工具护栏（工作台统一入口，严格继承生产保护与脱敏） |

---

**通用工具入口的允许范围**

- 允许八个 ELK 查询工具（envs、ping、indices、fields、search、trace、agg、query_dsl），参数须符合各自声明的 schema，并继续执行生产确认、DSL 和慢查询护栏。
- 允许 `code_services` 声明的查询参数、`code_repos` 的 grep 及省略或为 false 的 sync。仅对本地已就绪目标开放 `code_locate`：接收 env、host、service、repo、module、stack、context、max_snippets、confirm_production；服务端显式禁用自动 clone、刷新及索引准备。未就绪返回冲突并引导到准备流程。
- 其他工具、未列参数、类型错误及副作用组合直接拒绝，不能先调用再过滤结果。同步、诊断（含 fix）、GC、索引准备由专用入口提交任务并记录审计。未知工具默认拒绝。

## 五、关键验收场景

| 场景 | 预期结果 |
| --- | --- |
| 同一管理员从通用入口提交 code_repos(sync=true)、elk_doctor(fix=true)、code_locate(prepare=true)，再从专用入口重复提交同步 | 通用入口拒绝且无任务、无工作线程；专用入口只启动一个任务，重复提交关联同一 ID。 |
| 具名无 prod 权限成员请求生产日志 | 调用端收到拒绝，审计仅新增一条失败调用，总览与审计指向同一事件；无业务引用、无追踪入口。 |
| 回查 elk_trace、code_locate 两类失败样例 | 前者仅凭 ref_trace_id 打开同环境追踪，选择有堆栈的日志行后携带该行堆栈定位；后者只预填 env/ref_host/ref_repo，堆栈与结果初始为空。两条路径返回后均恢复原筛选。 |
| 分别开启和关闭 NO_AUTH，请求管理 API | 缺失、无效或已停用 Token 返回 401，普通成员返回 403。具名管理员可进入，查询生产仍需 prod 权限及显式确认。 |
| 分别通过直连和可信反代提交写请求 | 配置的公开 Origin 通过，不同协议、域名、端口及缺失 Origin 均返回 403。直连携带转发头不改变身份或限流键；反代覆盖入站头后按真实客户端分别限流。同一客户端连续鉴权失败触发封禁。 |
| 新增含 HTML 特殊字符的成员，打开含相同字符的日志和源码 | 页面逐字显示内容，动态内容不会生成额外 DOM 元素。 |
| 两个管理员同时新增不同成员，随后并发撤销彼此的管理员权限；停用后查看成员列表 | 两个新增成员均可查到；撤权后至少保留一个有效管理员；停用成员仍可在列表查到并恢复；轮换成功后的下一次请求即拒绝旧 Token。 |
| 预览 GC 后出现新候选，或原候选获得租约；在成员删除弹窗点击取消 | 新候选和受保护项均保留，结果列出跳过原因；取消删除后成员仍可用。 |
| 请求近 30 天指标，轮转文件只保留最近两天 | 审计页、总览和成员统计中超出覆盖范围的指标均显示实际覆盖范围，不能将缺失日期计为零调用。 |
| 后台同步/诊断任务与 `nohup` 建索引子进程运行期间重启服务 | 进程内任务（同步/诊断/GC）标为重启中断失败；独立 `nohup` 索引子进程按 `code_core._alive(pid)` 与日志结果核实，仍在运行则保持运行中、已完成则标成功。 |

## 六、排障、任务与运维反馈

| 方向 | 设计与验收 |
| --- | --- |
| 排障上下文 | 总览事件带时间窗口、环境、工具和事件标识进入调用列表；返回列表时恢复条件。`mcp.log` 坚持不保存原始查询语句或完整堆栈，仅允许记录低敏定位引用白名单：调 `elk_trace` / `elk_search(trace=...)` 时经格式校验与脱敏后记 `ref_trace_id`，并将可解析的查询窗口固定为 UTC 起止时间。历史记录缺少窗口时按审计时间前后各 15 分钟预填，界面注明估算并允许编辑。调 `code_*` 时记 `ref_host` / `ref_repo`。仅当记录含有效引用时才显示对应入口（跳代码定位时预填 `env/host/repo`，堆栈从 ELK 追踪结果带入）。生产追踪重新校验权限和确认。验收同时覆盖有追踪数据的失败和缺少上下文的权限拒绝。 |
| 后台任务 | 同步、建索引、准备 worktree、手动 clone、诊断及 GC 执行提交成功返回 HTTP 202 和任务 ID。按操作、规范化目标及影响结果的参数合并进行中的同类任务（仓库同步复用 `repo_sync._RUN_LOCK`，定时同步进行中时直接关联/复用而不重复触发）。管理员可通过 `GET /api/admin/tasks` 和 `GET /api/admin/tasks/<id>` 回查排队、运行、成功、失败，以及结果、失败原因和关联日志。任务状态和待投递审计事件在同一事务提交，投递按事件 ID 查重，恢复中断时补记终态。任务元数据使用 Python 标准库 SQLite（`/data/cache/admin-tasks.db`，WAL 模式）持久化，自动保留最近 200 条或 30 天，绝不持久化任何临时 `access_token`；按类型限并发（`repo_sync` / `doctor` / `gc` 各最多 1 个并行，索引/准备/clone 合计最多 2 个并行，超额排队）。服务重启时，进程内线程任务（`doctor` / `repo_sync` / `gc` / `repos_clone`）标记为中断失败，控制台在派发独立索引进程前持久化构建标识、目标工作树和提交。独立进程登记 PID 并保存本次运行的日志与终态，服务重启后按标识接管；旧任务仍按原 PID 与提交核对。克隆完成后单独保存阶段，后续准备失败时直接复用本地仓库。验收覆盖重复点击、刷新、重启恢复、失败重试及管理员鉴权。 |
| 状态时效 | 各卡片返回采集时间和覆盖范围，分别显示未探测、采集失败、过期、有效。探测超时保留带时间的上次结果；单个数据源失败时其他卡片继续展示。 |
| 管理变更审计 | 独立写入 `/data/cache/admin_audit.log`（JSONL，`10MB × 5` 轮转，与 `mcp.log` 分离并各自配备进程内线程安全写锁）。授权、撤权、轮换、删除、GC、手动同步、手动 clone 与 Doctor 修复均记录操作者、时间、动作、目标、结果及关联任务 ID；成员文件变更先记「已受理」，原子替换后记录同一操作 ID 的终态；仅终态表示成功或失败。权限调整保存前后差异，轮换仅记事件。写审计失败时区分策略：权限/Token 变更 `fail-closed` 直接拒绝保安全；磁盘释放类自救操作（GC、删 worktree、Doctor 修复）`fail-open` 降级写 `stderr` 并在响应附 `audit_warning`。用一次成功操作和一次拒绝验证记录，并检查日志中没有凭据。 |
| 总览性能 | 首屏读取轻量状态和已有快照；磁盘扫描、审计聚合与非生产 ELK 探活全部按需懒触发后台刷新（无人访问零开销；TTL：磁盘 5 分钟、日志聚合 30 秒、非生产 ELK 探活 5 分钟），同一数据源同时只执行一次（单飞）；生产环境永不自动探活，仅在显式确认后探测。首次访问无快照显示待采集。验收以冷启动和十个并发刷新验证首屏请求不扫描目录、同一轮只启动一次扫描，并对照空载基线记录 MCP 调用 P95。 |

## 七、按可上线流程分批交付

1. **查看故障**。交付具名管理员登录、总览、调用审计和运维日志。用失败记录验收从发现、筛选到回看的全过程，同时验证权限、覆盖时间和降级显示。
2. **执行维护**。交付成员管理、安全 GC、仓库同步、诊断及任务回查，接入变更审计和可写卷。以并发授权、预览后租约变化、重复提交和刷新回查验收。
3. **定位业务问题**。接入 ELK 追踪、堆栈定位和索引任务，复用前两批的上下文与任务协议。验收从审计进入追踪、定位到指定提交、重建索引及返回原列表，并验证生产权限与脱敏。

每批随功能提供对应的后端测试、页面交互验证及部署配置。离线原型用固定示例和本地任务状态演示流程。
