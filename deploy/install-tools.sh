#!/bin/sh
set -eu
cd /tools
exec 9>.install.lock
flock -x 9
# 恢复首次从旧目录切到版本链接时中断的切换。
if [ ! -e current ] && [ -d legacy-current ]; then ln -s legacy-current current; fi
version=$(node --version)
arch=$(node -p process.arch)
wanted="$GITNEXUS_VERSION $version $arch"
matches() {
  [ -x "$1/bin/node" ] && [ -x "$1/bin/gitnexus" ] && [ -f "$1/.installed" ] || return 1
  marker=$(cat "$1/.installed")
  # 宿主机快照已在应用镜像以服务 UID 完成索引测试；它有独立的 Node 补丁版本。
  case "$marker" in
    "$GITNEXUS_VERSION v"*\ "$arch host") return 0 ;;
  esac
  { [ "$marker" = "$wanted" ] || [ "$marker" = "$GITNEXUS_VERSION $version" ]; } &&
    [ "$("$1/bin/node" -p 'process.version+" "+process.arch')" = "$version $arch" ]
}
if [ "${ELK_SKIP_GITNEXUS_INSTALL:-0}" = 1 ]; then
  [ -x current/bin/gitnexus ] && [ -x current/bin/node ] || exit 1
  rm -f pending
  exit 0
fi
if matches current; then rm -f pending; exit 0; fi
if [ -f pending ] && matches "$(cat pending)"; then exit 0; fi
candidate=$(mktemp -d release.XXXXXXXX)
# 失败的 npm 安装只清理本进程刚创建、尚未发布的候选。
trap 'rm -rf -- "$candidate"' EXIT
chmod 755 "$candidate"
npm install -g --no-audit --prefix "/tools/$candidate" "gitnexus@$GITNEXUS_VERSION"
cp "$(command -v node)" "$candidate/bin/node"
echo "$wanted" > "$candidate/.installed"
echo "$candidate" > pending.tmp
trap - EXIT
mv pending.tmp pending
