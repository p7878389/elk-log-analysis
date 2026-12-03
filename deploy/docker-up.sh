#!/bin/sh
# Docker 一键部署（Linux / macOS）。容器 restart: unless-stopped，Docker 开机自启后服务随之常驻。
# 在部署目录（build-image.sh 生成的部署包解压处，如 /opt/elk-mcp）运行，不在源码仓库中运行；本脚本不构建镜像。
#   ./docker-up.sh [up] [--image 镜像] [--load 镜像包.tar.gz] [--tls] [--publish 8765]
#       首次运行：从模板创建 .env 后退出；在 .env 中填好 ELK 环境、密码等（全部用环境变量配置）再运行
#       之后：载入或拉取镜像 → 用 node 镜像安装 gitnexus（版本没变时跳过）→ 未配置成员 token 时生成管理员 token
#             写入 .env → 后台启动 → 等待 /healthz。服务器上不需要预装 node / gitnexus
#       --load 载入 build-image.sh --save 导出的镜像包，并把 ELK_IMAGE 设为其中的镜像
#       --image/--tls/--publish 写入 .env（ELK_IMAGE、COMPOSE_PROFILES、ELK_HTTP_PUBLISH），之后直接 docker compose up -d 也沿用
#   ./docker-up.sh status | logs | down        查看状态 / 跟踪日志 / 停止（保留数据卷）
set -eu
CALLER_DIR=$(pwd)
cd "$(dirname "$0")"

die() { echo "$*" >&2; exit 1; }

usage() { sed -n '2,10p' "$(basename "$0")" | sed 's/^# \{0,1\}//'; exit "${1:-0}"; }

# 部署目录与源码分离：源码仓库只负责构建镜像，配置、token 与数据都放在服务器的部署目录
in_source_repo() { [ -f ../scripts/mcp_http.py ] && [ -f ../Dockerfile ]; }

# .env 中设置 KEY=VALUE：已有（含注释掉的）则替换该行，否则追加
set_env() {
  awk -v k="$1" -v v="$2" '
    !done && ($0 ~ "^" k "=" || $0 ~ "^# *" k "=") { print k "=" v; done = 1; next }
    { print }
    END { if (!done) print k "=" v }' .env > .env.tmp
  cat .env.tmp > .env && rm -f .env.tmp   # 覆盖内容而非替换文件，保留 .env 的 600 权限
}

# .env 中 KEY 的值（取最后一个未注释的）
env_get() { sed -n "s/^$1=//p" .env 2>/dev/null | tail -n 1; }

# compose 实际使用的镜像：环境变量优先于 .env，与 compose 的变量替换规则一致
image_ref() {
  ref=${ELK_IMAGE:-}
  [ -n "$ref" ] || ref=$(env_get ELK_IMAGE)
  echo "${ref:-elk-mcp:latest}"
}

check_docker() {
  command -v docker >/dev/null 2>&1 || die "未找到 docker，请先安装 Docker Engine 或 Docker Desktop"
  docker compose version >/dev/null 2>&1 || die "需要 Docker Compose v2（docker compose 子命令）"
  docker info >/dev/null 2>&1 || die "Docker 未运行：sudo systemctl start docker，或启动 Docker Desktop"
}

# 首次运行只创建 .env，不启动：模板里没有真实的 ELK 地址和密码
init_files() {
  CREATED=""
  if [ ! -f .env ]; then
    (umask 077 && cp .env.example .env)
    CREATED=".env"
  fi
}

# ELK 环境：.env 的 ELK_ENVIRONMENTS / ELK_ENVS，或改用文件 config/envs.json
check_elk_config() {
  [ -n "$(env_get ELK_ENVIRONMENTS)" ] || [ -n "$(env_get ELK_ENVS)" ] || [ -f config/envs.json ] \
    || die "未配置 ELK 环境：在 .env 中填写 ELK_ENVS 与 ELK_<环境>_URL/INDEX/USERNAME/PASSWORD（见 .env.example），或提供 config/envs.json"
  if grep -q '^ELK_[A-Z0-9_]*_URL=.*\.example\.com' .env; then
    echo "提示：.env 中仍有 example.com 示例地址，请改成实际的 Kibana / ES 地址"
  fi
}

load_image() {
  [ -f "$1" ] || die "镜像包不存在：$1"
  out=$(docker load -i "$1") || die "载入镜像失败：$1"
  printf '%s\n' "$out"
  loaded=$(printf '%s\n' "$out" | sed -n 's/^Loaded image: //p' | head -n 1)
  [ -n "$loaded" ] || die "镜像包中没有带标签的镜像，请用 --image 指定"
  [ -n "$IMAGE" ] || IMAGE=$loaded
}

# 镜像不在本机时从镜像仓库拉取；本地构建、未推送的镜像需要先 --load
ensure_image() {
  ref=$(image_ref)
  docker image inspect "$ref" >/dev/null 2>&1 && return 0
  echo "本机没有镜像 ${ref}，尝试从镜像仓库拉取"
  docker compose pull elk-mcp || die "无法获取镜像 ${ref}：用 --load 载入 build-image.sh --save 导出的镜像包，或先 docker login 镜像仓库"
}

. ./check-storage.sh
. ./host-reuse.sh

# 在镜像内运行 gen-token：宿主机不需要 Python；token 只在终端显示这一次
gen_admin_token() {
  out=$(docker compose run --rm --no-deps -T elk-mcp python /app/scripts/mcp_http.py gen-token admin) \
    || die "生成 token 失败"
  token=$(printf '%s\n' "$out" | sed -n 's/^  \(elk_[A-Za-z0-9_-]*\)$/\1/p')
  line=$(printf '%s\n' "$out" | sed -n 's/^  \({.*}\)$/\1/p' \
    | sed 's/"prod": false, "admin": false/"prod": true, "admin": true/')
  [ -n "$token" ] && [ -n "$line" ] || die "无法解析 gen-token 输出：$out"
  set_env ELK_HTTP_TOKENS "[$line]"
  ADMIN_TOKEN=$token
}

# 首次启动且未配置管理员密码时，初始化 /data/admin_users.json 并生成一次性初始密码（首次登录强制改密）
init_admin_user() {
  admin_user=${ELK_ADMIN_USERNAME:-$(env_get ELK_ADMIN_USERNAME)}
  [ -n "$admin_user" ] || admin_user=admin
  out=$(docker compose run --rm --no-deps -T elk-mcp python /app/scripts/mcp_http.py admin-user set-password "$admin_user" --generate --must-change) \
    || die "初始化管理控制台管理员账号失败"
  pass=$(printf '%s\n' "$out" | sed -n 's/^  \([A-Za-z0-9]\{10,\}\)$/\1/p' | head -n 1)
  [ -n "$pass" ] || die "无法解析初始管理员密码输出：$out"
  ADMIN_INIT_USER=$admin_user
  ADMIN_INIT_PASS=$pass
}

# 存储目录写成宿主机路径时预先创建：否则 Docker 会以 root 自动创建，elk-mcp（uid 10001）无法写入。
# ELK_DATA_DIR / ELK_REPOS_DIR 由 elk-mcp 读写，需授权给 10001；ELK_GITNEXUS_TOOLS_DIR / ELK_CADDY_DIR
# 由以 root 运行的 gitnexus-install / caddy 写入，只需存在。config/ 下实际使用的 json 文件同样授权给 10001。
# Linux 上 bind mount 按宿主机权限判断；Docker Desktop 不受影响。
prepare_dirs() {
  for v in ELK_DATA_DIR ELK_REPOS_DIR ELK_GITNEXUS_TOOLS_DIR ELK_CADDY_DIR; do
    d=$(printenv "$v" || env_get "$v")
    case "$d" in
      "") continue ;;
      /*) mkdir -p "$d" ;;
      *) die "$v 需要宿主机绝对路径：$d" ;;
    esac
    if [ "$(uname -s)" = Linux ] && [ "$(id -u)" = 0 ]; then
      case "$v" in ELK_DATA_DIR|ELK_REPOS_DIR) chown 10001:10001 "$d";; esac
    fi
  done
  if [ "$(uname -s)" = Linux ] && [ "$(id -u)" = 0 ]; then
    for f in config/envs.json config/tokens.json; do
      if [ -f "$f" ]; then chown 10001:10001 "$f" && chmod 600 "$f"; fi
    done
  fi
}

wait_healthy() {
  i=0
  while [ $i -lt 30 ]; do
    state=$(docker inspect -f '{{.State.Health.Status}}' "$(docker compose ps -q elk-mcp)" 2>/dev/null || true)
    if [ "$state" = healthy ]; then
      return 0
    fi
    sleep 2
    i=$((i + 1))
  done
  docker compose logs --tail 30 elk-mcp >&2
  die "服务 60 秒内未就绪，以上是最近日志"
}

boot_hint() {
  if command -v systemctl >/dev/null 2>&1 && [ "$(systemctl is-enabled docker 2>/dev/null)" != enabled ]; then
    echo "提示：Docker 未设为开机自启，重启后服务不会恢复；执行 sudo systemctl enable docker"
  elif [ "$(uname -s)" = Darwin ]; then
    echo "提示：需在 Docker Desktop 设置中勾选 Start Docker Desktop when you sign in，登录后服务自动恢复"
  fi
}

# 在宿主机侧探测默认出口 IP（避免容器内回落到 127.0.0.1 或容器网桥 IP），未显式配置时透传给容器
detect_host_ip() {
  [ -z "${ELK_HOST_IP:-}" ] && [ -z "$(env_get ELK_HOST_IP)" ] || return 0
  ip=""
  if command -v ip >/dev/null 2>&1; then
    ip=$(ip -4 route get 1.1.1.1 2>/dev/null | sed -n 's/.*src \([0-9.]*\).*/\1/p' | head -n 1 || true)
  fi
  if [ -z "$ip" ] && command -v route >/dev/null 2>&1 && command -v ipconfig >/dev/null 2>&1; then
    iface=$(route -n get default 2>/dev/null | sed -n 's/.*interface: *//p' | head -n 1 || true)
    [ -z "$iface" ] || ip=$(ipconfig getifaddr "$iface" 2>/dev/null || true)
  fi
  if [ -z "$ip" ]; then
    py=$(command -v python3 || command -v python || true)
    if [ -n "$py" ]; then
      ip=$("$py" -c 'import socket; s=socket.socket(socket.AF_INET,socket.SOCK_DGRAM); s.connect(("8.8.8.8",80)); print(s.getsockname()[0]); s.close()' 2>/dev/null || true)
    fi
  fi
  if [ -z "$ip" ] && command -v hostname >/dev/null 2>&1; then
    ip=$(hostname -I 2>/dev/null | tr ' ' '\n' | grep -E '^[0-9]+\.[0-9]+\.[0-9]+\.[0-9]+$' | grep -vE '^(127\.|169\.254\.|172\.17\.|0\.)' | head -n 1 || true)
  fi
  case "$ip" in
    ""|127.*|0.*|169.254.*) return 0 ;;
  esac
  export ELK_HOST_IP="$ip"
}

cmd_up() {
  [ -n "$LOAD" ] && load_image "$LOAD"
  init_files
  [ -n "$IMAGE" ] && set_env ELK_IMAGE "$IMAGE"
  [ -n "$TLS" ] && set_env COMPOSE_PROFILES tls
  [ -n "$PUBLISH" ] && set_env ELK_HTTP_PUBLISH "$PUBLISH"
  if [ -n "$CREATED" ]; then
    echo "已从模板创建：$CREATED"
    echo "请在 .env 中填写 ELK 环境（ELK_ENVS、ELK_<环境>_URL/INDEX/USERNAME/PASSWORD）、GitLab 令牌等，再重新运行本脚本"
    exit 0
  fi
  check_elk_config
  ensure_image
  detect_storage
  detect_host_ip
  prepare_dirs   # 在任何 docker compose run 之前：否则 Docker 会以 root 自动创建宿主机数据目录
  before=$(docker compose ps -q elk-mcp)
  old=""
  if [ -n "$before" ]; then old=$(docker exec "$before" readlink -f /opt/gitnexus/current); fi
  import_host_tools
  ADMIN_TOKEN=""
  if [ -z "$(env_get ELK_HTTP_TOKENS)" ] && [ ! -f config/tokens.json ]; then
    registered=$(docker compose run --rm --no-deps -T elk-mcp python -c 'import os; print(int(os.path.isfile(os.environ["ELK_HTTP_TOKENS_FILE"])))')
    [ "$registered" = 1 ] || gen_admin_token
  fi
  ADMIN_INIT_USER=""
  ADMIN_INIT_PASS=""
  case "${ELK_HTTP_ADMIN_UI:-$(env_get ELK_HTTP_ADMIN_UI)}" in
    0|false|False|FALSE|no|NO) ;;
    *)
      if [ -z "${ELK_ADMIN_PASSWORD:-$(env_get ELK_ADMIN_PASSWORD)}" ] \
         && [ -z "${ELK_ADMIN_PASSWORD_HASH:-$(env_get ELK_ADMIN_PASSWORD_HASH)}" ]; then
        has_admin=$(docker compose run --rm --no-deps -T elk-mcp python -c 'import sys; sys.path.insert(0, "/app/scripts"); import admin_users; print(int(admin_users.has_configured_users()))')
        [ "$has_admin" = 1 ] || init_admin_user
      fi
      ;;
  esac
  docker compose up -d
  if [ -n "$before" ] && [ "$before" = "$(docker compose ps -q elk-mcp)" ]; then
    new=$(docker exec "$before" readlink -f /opt/gitnexus/current)
    [ "$new" = "$old" ] || docker compose restart elk-mcp
  fi
  wait_healthy
  reuse_host_indexes
  addr=$(docker compose port elk-mcp 8765)
  echo
  scheme=http
  [ -z "${ELK_HTTP_CERT:-$(env_get ELK_HTTP_CERT)}" ] || scheme=https
  origin="$scheme://$addr"
  domain=${ELK_DOMAIN:-$(env_get ELK_DOMAIN)}
  [ -z "$domain" ] || origin="https://$domain"
  echo "管理控制台 $origin/admin/  MCP $origin/mcp（镜像 $(image_ref)）"
  [ -n "$domain${ELK_HTTP_ADMIN_ORIGIN:-$(env_get ELK_HTTP_ADMIN_ORIGIN)}" ] || echo "管理写操作需设置 ELK_HTTP_ADMIN_ORIGIN 为浏览器实际来源"
  case ",${COMPOSE_PROFILES:-$(env_get COMPOSE_PROFILES)}," in *,tls,*) [ -n "${ELK_HTTP_TRUSTED_PROXIES:-$(env_get ELK_HTTP_TRUSTED_PROXIES)}" ] || echo "请配置可信反代地址以按客户端限流";; esac
  if [ -n "$ADMIN_INIT_PASS" ]; then
    echo "已初始化管理控制台管理员账号（首次登录需修改密码，仅显示这一次，请妥善保存）："
    echo
    echo "  用户名: $ADMIN_INIT_USER"
    echo "  初始密码: $ADMIN_INIT_PASS"
    echo
    echo "重置密码：docker compose exec elk-mcp python /app/scripts/mcp_http.py admin-user reset-password $ADMIN_INIT_USER"
  fi
  if [ -n "$ADMIN_TOKEN" ]; then
    echo "已生成管理员 token（prod、admin 权限，只显示这一次，请妥善保存）："
    echo
    echo "  $ADMIN_TOKEN"
    echo
    echo "已写入 .env 的 ELK_HTTP_TOKENS。添加成员：docker compose exec elk-mcp python /app/scripts/mcp_http.py gen-token <成员名>，"
    echo "把输出的 JSON 加进 ELK_HTTP_TOKENS 数组后运行 ./docker-up.sh"
  fi
  boot_hint
}

ACTION=up IMAGE="" LOAD="" TLS="" PUBLISH=""
while [ $# -gt 0 ]; do
  case "$1" in
    up|status|logs|down) ACTION=$1 ;;
    --image) [ $# -ge 2 ] || usage 1; IMAGE=$2; shift ;;
    --load) [ $# -ge 2 ] || usage 1; LOAD=$2; shift ;;
    --tls) TLS=1 ;;
    --publish) [ $# -ge 2 ] || usage 1; PUBLISH=$2; shift ;;
    -h|--help) usage ;;
    *) echo "未知参数：$1" >&2; usage 1 ;;
  esac
  shift
done

if in_source_repo; then
  die "当前在源码仓库中。请在源码仓库执行 deploy/build-image.sh 构建镜像并生成部署包，再到服务器的部署目录（如 /opt/elk-mcp）解压后运行 ./docker-up.sh"
fi
# --load 的相对路径按调用时的目录解析，而脚本已切换到部署目录
case "$LOAD" in ""|/*) ;; *) LOAD="$CALLER_DIR/$LOAD" ;; esac

check_docker
case "$ACTION" in
  up) cmd_up ;;
  status) docker compose ps ;;
  logs) docker compose logs -f --tail 200 ;;
  down) docker compose down ;;
esac
