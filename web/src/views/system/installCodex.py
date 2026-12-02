"""Install selected servers with the user's Codex CLI and atomically publish validated TOML."""
import base64
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile

settings = json.loads(base64.b64decode(sys.argv[1]))
home = Path(os.environ.get("CODEX_HOME") or Path.home() / ".codex")
home.mkdir(parents=True, exist_ok=True)
config = (home / "config.toml").resolve()
original = config.read_bytes() if config.exists() else None
with tempfile.TemporaryDirectory(dir=config.parent) as tmp:
    staged = Path(tmp) / "config.toml"
    staged.touch(mode=0o600)
    staged.write_bytes(original or b"")
    env = dict(os.environ, CODEX_HOME=tmp)
    for name in settings["names"]:
        subprocess.run(["codex", "mcp", "remove", name], env=env, check=True)
    with staged.open("a", encoding="utf-8") as output:
        output.write("\n" + settings["toml"] + "\n")
    for name in settings["names"]:
        subprocess.run(["codex", "mcp", "get", name, "--json"], env=env,
                       stdout=subprocess.DEVNULL, check=True)
    if (config.read_bytes() if config.exists() else None) != original:
        sys.exit("Codex 配置已被其他进程修改，请重新执行安装")
    os.replace(staged, config)
print("OK ->", config)
