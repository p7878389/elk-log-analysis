# Linux 宿主机探测。候选工具只读挂载，在应用镜像内验证。
import_host_tools() {
  [ "$(uname -s)" = Linux ] || return 0
  [ "${ELK_SKIP_GITNEXUS_INSTALL:-$(env_get ELK_SKIP_GITNEXUS_INSTALL)}" != 1 ] || return 0
  node_path=${ELK_HOST_NODE:-$(env_get ELK_HOST_NODE)}
  node_path=${node_path:-$(command -v node || true)}
  gn_path=${ELK_HOST_GITNEXUS:-$(env_get ELK_HOST_GITNEXUS)}
  gn_path=${gn_path:-$(command -v gitnexus || true)}
  if [ -z "$node_path" ] || [ -z "$gn_path" ]; then
    echo "未发现宿主机工具，按工具卷缓存或 npm 安装流程继续"
    return 0
  fi
  node_path=$(realpath "$node_path") || return 0
  pkg=$(realpath "$gn_path") || return 0
  if [ -d "$pkg/lib/node_modules/gitnexus" ]; then pkg="$pkg/lib/node_modules/gitnexus"; fi
  while [ "$pkg" != / ] && [ ! -f "$pkg/package.json" ]; do pkg=$(dirname "$pkg"); done
  if [ "$pkg" = / ] || [ ! -x "$node_path" ]; then
    echo "无法解析宿主机安装路径，沿用 Docker 安装流程"
    return 0
  fi
  version=${ELK_GITNEXUS_VERSION:-$(env_get ELK_GITNEXUS_VERSION)}
  docker compose run --rm --no-deps -T -v "$node_path:/host/node:ro" -v "$pkg:/host/package:ro" \
    gitnexus-activate python /deploy/activate-tools.py --import-host "${version:-1.6.12}" ||
    echo "宿主机工具未通过验证，沿用 Docker 安装流程"
}

reuse_host_indexes() {
  [ "$(uname -s)" = Linux ] || return 0
  registry="${GITNEXUS_HOME:-$HOME/.gitnexus}/registry.json"
  [ -r "$registry" ] || return 0
  repos=${ELK_REPOS_DIR:-$(env_get ELK_REPOS_DIR)}
  data=${ELK_DATA_DIR:-$(env_get ELK_DATA_DIR)}
  if [ -z "$repos$data" ]; then
    echo "发现 $registry，当前使用 Docker 命名卷；继续使用卷内索引"
    return 0
  fi
  docker compose exec -T elk-mcp python -c "$(cat host_indexes.py)" "$repos" "$data" < "$registry" ||
    echo "宿主机索引核验失败，仍可使用现有索引或按需建立索引"
}
