# 调用方已切到部署目录。只收集卷标签和挂载信息，不传递容器配置或凭据。
detect_storage() {
  project=${COMPOSE_PROJECT_NAME:-$(env_get COMPOSE_PROJECT_NAME)}
  data_dir=${ELK_DATA_DIR:-$(env_get ELK_DATA_DIR)}
  repos_dir=${ELK_REPOS_DIR:-$(env_get ELK_REPOS_DIR)}
  if [ -n "$project" ] || { [ -n "$data_dir" ] && [ -n "$repos_dir" ]; }; then
    echo "存储映射 /data=${data_dir:-${project}_elk-data} /repos=${repos_dir:-${project}_elk-repos}"
    return
  fi
  inventory=$(docker volume ls --format 'v|{{.Name}}|{{.Label "com.docker.compose.project"}}|{{.Label "com.docker.compose.volume"}}')
  ids=$(docker ps -aq --filter label=com.docker.compose.service=elk-mcp)
  if [ -n "$ids" ]; then
    mounts=$(docker inspect --format 'c|{{index .Config.Labels "com.docker.compose.project"}}|{{json .Mounts}}' $ids)
    inventory="$inventory
$mounts"
  fi
  if [ -n "$data_dir$repos_dir" ] && printf '%s\n' "$inventory" | grep -Eq '^c\||^v\|[^|]+_elk-(data|repos)\|'; then
    die "只配置了一侧目录且检测到历史存储；请明确设置 COMPOSE_PROJECT_NAME 或两侧存储路径"
  fi
  selected=$(printf '%s\n' "$inventory" | docker run --rm -i --network none --entrypoint python "$(image_ref)" -c "$(cat storage_check.py)")
  if [ -n "$selected" ]; then
    set_env COMPOSE_PROJECT_NAME "$selected"
    export COMPOSE_PROJECT_NAME="$selected"
    echo "沿用历史卷：${selected}_elk-data、${selected}_elk-repos"
  fi
}
