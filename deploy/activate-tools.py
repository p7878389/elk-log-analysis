"""Validate staged native modules in the application image, then switch the tools link."""
import fcntl
import os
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
        else:
            activate()
