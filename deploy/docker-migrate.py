"""Offline Linux migration. Run against a local Docker Engine while deployments are stopped."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import stat
import subprocess
import sys
import tempfile


def manifest(root):
    """Hash names, metadata, link targets and regular contents without following links."""
    digest = hashlib.sha256()
    def visit(path):
        st = path.lstat()
        entry = [str(path.relative_to(root)), st.st_mode, st.st_uid, st.st_gid,
                 int(st.st_mtime)]
        if path.is_symlink():
            entry.append(os.readlink(path))
        elif path.is_file():
            content = hashlib.sha256()
            with path.open("rb") as src:
                for chunk in iter(lambda: src.read(1024 * 1024), b""):
                    content.update(chunk)
            entry.append(content.hexdigest())
        elif not path.is_dir():
            raise ValueError("不支持迁移特殊文件: " + str(path))
        digest.update(json.dumps(entry).encode() + b"\n")
        if stat.S_ISDIR(st.st_mode):
            for child in sorted(path.iterdir()):
                visit(child)
    visit(root)
    return digest.hexdigest()


def docker(*args):
    return subprocess.check_output(["docker", *map(str, args)], text=True).strip()


def overlapping(a, b):
    return os.path.commonpath([a, b]) in (str(a), str(b))


def update_env(values, mappings):
    path = Path(".env")
    lines = path.read_text().splitlines()
    # Values must also be readable by the deployment wrappers.
    for key, value in values.items():
        lines = [line for line in lines if not re.match(r"^\s*(?:export\s+)?" + key + r"\s*=", line)]
        if value is not None:
            lines.append(key + "=" + value)
    with tempfile.NamedTemporaryFile(dir=".", prefix=".env.backup.", delete=False) as backup:
        shutil.copy2(path, backup.name)
    with tempfile.NamedTemporaryFile(mode="w", dir=".", prefix=".env.migrate.", delete=False) as staged:
        os.fchmod(staged.fileno(), stat.S_IMODE(path.stat().st_mode))
        os.fchown(staged.fileno(), path.stat().st_uid, path.stat().st_gid)
        staged.write("\n".join(lines) + "\n")
        staged.flush()
        os.fsync(staged.fileno())
    try:
        model = json.loads(docker("compose", "--env-file", staged.name, "config", "--format", "json"))
        for role, _, destination in mappings:
            service = "caddy" if role == "caddy-data" else "elk-mcp"
            if service not in model["services"]:
                model = json.loads(docker("compose", "--env-file", staged.name, "--profile", "tls",
                                          "config", "--format", "json"))
            target = "/repos" if role == "elk-repos" else "/data"
            mount = next(m for m in model["services"][service]["volumes"] if m["target"] == target)
            source = mount["source"]
            if mount["type"] == "volume":
                source = model["volumes"][source]["name"]
            if source != destination:
                raise ValueError("Compose 有效挂载与目标不符: " + source + " -> " + destination)
    except Exception:
        os.unlink(staged.name)
        raise
    os.replace(staged.name, path)
    print("原配置备份", backup.name)


def check_history():
    worktrees = Path("/data/cache/worktrees")
    heads = {}
    for directory, children, files in os.walk(worktrees):
        if ".git" in files:
            heads[directory] = subprocess.check_output(
                ["git", "-C", directory, "rev-parse", "--verify", "HEAD"], text=True).strip()
            children.clear()
    registry = Path("/data/gitnexus/registry.json")
    indexes = json.loads(registry.read_text()) if registry.exists() else []
    results = {}
    for item in indexes:
        result = subprocess.check_output(["gitnexus", "cypher", "MATCH (n:File) RETURN count(n) AS files",
                                          "--repo", item["name"]], text=True)
        if not re.search(r"\bfiles\b", result):
            raise ValueError("历史索引查询未返回预期字段: " + item["name"])
        results[item["name"]] = result.strip()
    print(json.dumps([heads, results], sort_keys=True))


def migrate():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--from-project", required=True)
    target = parser.add_mutually_exclusive_group(required=True)
    target.add_argument("--to-project")
    target.add_argument("--to-dir", type=Path)
    for key in ("data", "repos"):
        parser.add_argument("--from-" + key + "-vol")
    for flag in ("include-caddy", "update-env", "dry-run"):
        parser.add_argument("--" + flag, action="store_true")
    parser.add_argument("--tools-source", help="供索引只读查询的工具卷名或宿主机绝对目录")
    parser.add_argument("--image", help="本机已有的 elk-mcp 镜像")
    args = parser.parse_args()
    for project in (args.from_project, args.to_project):
        if project and not re.fullmatch("[a-z0-9][a-z0-9_-]*", project):
            parser.error("无效项目名")
    if args.to_dir and (not args.to_dir.is_absolute() or any(c in str(args.to_dir) for c in ",$#\r\n")):
        parser.error("目标必须为绝对路径，不能包含逗号或换行")
    image = args.image or docker("compose", "config", "--images", "elk-mcp")
    docker("image", "inspect", image)
    existing = set(docker("volume", "ls", "-q").splitlines())
    roles = [("elk-data", "data", args.from_data_vol), ("elk-repos", "repos", args.from_repos_vol)]
    if args.include_caddy:
        roles.append(("caddy-data", "caddy", None))
    mappings, paths, names, updates = [], [], set(), {}
    if args.to_project:
        updates["COMPOSE_PROJECT_NAME"] = args.to_project
    for role, folder, override in roles:
        src = override or args.from_project + "_" + role
        dst = args.to_project + "_" + role if args.to_project else str((args.to_dir / folder).resolve())
        if src not in existing or src in names or dst == src or dst in names:
            raise ValueError("源卷缺失或映射重叠: " + src + " -> " + dst)
        names.update((src, dst))
        for name in (src, dst):
            if name in existing:
                info = json.loads(docker("volume", "inspect", name))[0]
                if info["Driver"] != "local" or info.get("Options"):
                    raise ValueError("仅支持标准本地命名卷: " + name)
                loc = Path(info["Mountpoint"]).resolve()
            elif name == dst and args.to_dir:
                loc = Path(dst)
            else:
                continue
            if any(overlapping(loc, other) for other in paths):
                raise ValueError("源目标路径重叠: " + str(loc))
            paths.append(loc)
        updates["ELK_" + folder.upper() + "_DIR"] = None if args.to_project else dst
        mappings.append((role, src, dst))
    for cid in docker("ps", "-q").splitlines():
        mounts = json.loads(docker("inspect", "-f", "{{json .Mounts}}", cid))
        if any(m.get("Name") in names or any(overlapping(Path(m["Source"]).resolve(), path)
               for path in paths) for m in mounts if m.get("Source")):
            raise ValueError("请先停止使用迁移挂载的容器: " + cid)
    def run(mounts, *cmd):
        flags = [x for m in mounts for x in ("--mount", m)]
        return docker("run", "--rm", "--pull=never", "--network", "none", "--user", "0",
                      *flags, "--entrypoint", cmd[0], image, *cmd[1:])
    verify = "type=bind,src=" + str(Path(__file__).resolve()) + ",dst=/verify.py,readonly"
    for role, src, dst in mappings:
        source = "type=volume,src=" + src + ",dst=/src,readonly"
        print(src, "->", dst, run([source], "du", "-sh", "/src"))
        if dst in existing or (args.to_dir and Path(dst).exists()):
            dest = ("type=bind" if args.to_dir else "type=volume") + ",src=" + dst + ",dst=/dst,readonly"
            if run([dest], "ls", "-A", "/dst"):
                raise ValueError("目标非空: " + dst)
    print("配置映射", updates)
    if args.dry_run:
        return
    for role, src, dst in mappings:
        if args.to_dir:
            Path(dst).mkdir(parents=True, exist_ok=True)
        elif dst not in existing:
            docker("volume", "create", "--label", "com.docker.compose.project=" + args.to_project,
                   "--label", "com.docker.compose.volume=" + role, dst)
        mounts = ["type=volume,src=" + src + ",dst=/src,readonly",
                  ("type=bind" if args.to_dir else "type=volume") + ",src=" + dst + ",dst=/dst", verify]
        run(mounts, "bash", "-euo", "pipefail", "-c",
            'test -z "$(ls -A /dst)" && tar -C /src -cf - . | tar --numeric-owner -C /dst -xpf -')
        run(mounts, "python", "/verify.py", "--compare")
    # 容器内绝对路径必须和旧部署相同，避免宿主机路径造成假阳性。
    tool = args.tools_source or args.from_project + "_gitnexus-tools"
    def history(target):
        flags = []
        for role, src, dst in mappings[:2]:
            location = dst if target else src
            kind = "bind" if location.startswith("/") else "volume"
            folder = "/data" if role == "elk-data" else "/repos"
            flags.extend(["--mount", f"type={kind},src={location},dst={folder},readonly"])
        if tool in existing or Path(tool).is_absolute():
            kind = "bind" if Path(tool).is_absolute() else "volume"
            flags.extend(["--mount", f"type={kind},src={tool},dst=/opt/gitnexus,readonly"])
        return docker("run", "--rm", "--pull=never", "--network", "none", "--read-only", "--tmpfs", "/tmp",
                      "--user", "10001:10001", *flags, "--mount", verify, "-e", "HOME=/tmp",
                      "-e", "PATH=/opt/gitnexus/current/bin:/usr/local/bin:/usr/bin:/bin",
                      "--entrypoint", "python", image, "/verify.py", "--check-history")
    if history(False) != history(True):
        raise ValueError("迁移后的 worktree HEAD 或索引查询结果不同，配置未切换")
    if args.update_env:
        update_env(updates, mappings)


if __name__ == "__main__":
    if sys.argv[1:] == ["--check-history"]:
        check_history()
        sys.exit(0)
    if sys.argv[1:] == ["--compare"]:
        sys.exit(0 if manifest(Path("/src")) == manifest(Path("/dst")) else "文件清单或内容校验失败")
    try:
        migrate()
    except (ValueError, OSError, subprocess.CalledProcessError) as exc:
        sys.exit(str(exc))
