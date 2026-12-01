"""Register matching in-place indexes only within the deployment's existing mounts."""
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile


def mapped_repo(raw, repos, data):
    path = Path(raw)
    if not path.is_absolute() or ".." in path.parts:
        return None
    for source, target in ((repos, "/repos"), (data and str(Path(data) / "cache/worktrees"), "/data/cache/worktrees")):
        if source and path.is_relative_to(source):
            local = Path(target) / path.relative_to(source)
            if local.resolve().is_relative_to(target):
                return local
    return None


def check(item, repos, data):
    raw = item["path"]
    repo = mapped_repo(raw, repos, data)
    if not repo or not repo.is_dir() or item.get("storagePath") != str(Path(raw) / ".gitnexus"):
        return False
    index = repo / ".gitnexus"
    if index.is_symlink() or not (index / "meta.json").is_file():
        return False
    def run(*args, env=None):
        return subprocess.check_output(args, cwd=repo, text=True, env=env, timeout=60).strip()
    head = run("git", "rev-parse", "HEAD")
    meta = json.loads((index / "meta.json").read_text())
    if head != item.get("lastCommit") or head != meta.get("lastCommit"):
        return False
    if run("git", "status", "--porcelain", "--untracked-files=no"):
        return False
    registry = Path(os.environ["GITNEXUS_HOME"]) / "registry.json"
    if registry.exists():
        entries = json.loads(registry.read_text())
        if any(e.get("path") == str(repo) or e.get("name") == repo.name for e in entries):
            return False
    with tempfile.TemporaryDirectory() as tmp:
        env = dict(os.environ, GITNEXUS_HOME=tmp)
        run("gitnexus", "index", str(repo), env=env)
        result = json.loads(run("gitnexus", "cypher", "MATCH (n:File) RETURN count(n) AS files",
                                "--repo", str(repo), env=env))
        if result.get("row_count") != 1 or "files" not in result.get("markdown", ""):
            return False
    run("gitnexus", "index", str(repo))
    print("已验证并登记历史索引", repo)
    return True


if __name__ == "__main__":
    count = 0
    for entry in json.load(sys.stdin):
        try:
            count += check(entry, *sys.argv[1:])
        except (OSError, ValueError, TypeError, KeyError, subprocess.SubprocessError) as exc:
            print("跳过未通过验证的宿主机索引:", exc, file=sys.stderr)
    print("本次复用宿主机索引数:", count)
