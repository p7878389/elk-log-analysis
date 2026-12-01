"""Validate staged native modules in the application image, then switch the tools link."""
import fcntl
import os
import json
import shutil
from pathlib import Path
import sys
import subprocess
import tempfile


def activate():
    current = Path("current")
    previous = Path("previous")
    if not current.exists() and Path("legacy-current").is_dir():
        replace_link(current, "legacy-current")
    pending = Path("pending")
    version = pending.read_text().strip() if pending.exists() else "current"
    if version != "current" and (not version.startswith("release.") or "/" in version):
        raise ValueError("无效的候选目录")
    root = Path(version).resolve()
    env = dict(os.environ, PATH=str(root / "bin") + ":" + os.environ["PATH"])
    # 按实际应用 UID 验证，测试仓库、缓存与登记表均在临时目录。
    with tempfile.TemporaryDirectory() as tmp:
        os.chown(tmp, 10001, 10001)
        env.update(HOME=tmp, GITNEXUS_HOME=tmp + "/registry")
        def run(*args):
            subprocess.run(args, cwd=tmp, env=env, user=10001, group=10001,
                           extra_groups=[], check=True, timeout=300)
        run(str(root / "bin/gitnexus"), "--version")
        if version == "current":
            return
        run("git", "init", "-q")
        sample = Path(tmp, "sample.py")
        sample.write_text("def example():\n    return 1\n")
        run("git", "add", "sample.py")
        run("git", "-c", "user.name=probe", "-c", "user.email=probe@localhost", "commit", "-qm", "probe")
        run(str(root / "bin/gitnexus"), "analyze", "--index-only")
    if current.is_symlink() and current.resolve() == root:
        pending.unlink()
        return
    if current.is_symlink():
        if previous.is_dir() and not previous.is_symlink():
            archived = Path(tempfile.mkdtemp(prefix="legacy.", dir="."))
            previous.rename(archived)
        replace_link(previous, os.readlink(current))
    elif current.exists():
        # 旧格式是目录，保留原内容，后续版本均用链接原子替换。
        legacy = Path("legacy-current")
        current.rename(legacy)
        replace_link(previous, legacy.name)
    replace_link(current, version)
    pending.unlink()
    print("GITNEXUS_INSTALLED", version)


def import_host(version):
    if any(Path(p).exists() for p in ("current", "pending", "legacy-current")):
        print("优先使用现有工具卷")
        return
    package = Path("/host/package").resolve()
    meta = json.loads((package / "package.json").read_text())
    if meta.get("name") != "gitnexus" or meta.get("version") != version:
        raise ValueError("宿主机 GitNexus 版本不匹配")
    entry = meta["bin"]
    entry = Path(entry["gitnexus"] if isinstance(entry, dict) else entry)
    if entry.is_absolute() or ".." in entry.parts:
        raise ValueError("无效的包入口")
    # npm 全局包内的相对链接必须在复制后仍指向同一棵目录树。
    for path in package.rglob("*"):
        if path.is_symlink() and (Path(os.readlink(path)).is_absolute()
                                  or not path.resolve().is_relative_to(package)):
            raise ValueError("包引用了外部依赖目录")
    candidate = Path(tempfile.mkdtemp(prefix="release.", dir="."))
    try:
        candidate.chmod(0o755)
        dest = candidate / "lib/node_modules/gitnexus"
        shutil.copytree(package, dest, symlinks=True)
        binaries = candidate / "bin"
        binaries.mkdir()
        node = binaries / "node"
        shutil.copy2("/host/node", node)
        (binaries / "gitnexus").symlink_to(Path("../lib/node_modules/gitnexus") / entry)
        runtime = subprocess.check_output([str(node.resolve()), "-p", "process.version+' '+process.arch"],
                                          user=10001, group=10001, extra_groups=[], text=True, timeout=10).strip()
        (candidate / ".installed").write_text(f"{version} {runtime} host\n")
        Path("pending").write_text(candidate.name)
        activate()
    except Exception:
        if not Path("current").exists():
            Path("pending").unlink(missing_ok=True)
            shutil.rmtree(candidate)
        raise


def replace_link(path, target):
    staged = Path(".switch-link")
    staged.unlink(missing_ok=True)
    staged.symlink_to(target)
    staged.replace(path)


if __name__ == "__main__":
    os.chdir("/tools")
    with open(".install.lock", "a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        if sys.argv[1:] == ["--rollback"]:
            if not Path("previous").exists():
                sys.exit("没有可恢复的已验证版本")
            replace_link(Path("current"), Path("previous").resolve().name)
            Path("pending").unlink(missing_ok=True)
        elif sys.argv[1:2] == ["--import-host"]:
            import_host(sys.argv[2])
        else:
            activate()
