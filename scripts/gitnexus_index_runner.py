"""控制台独立索引进程。运行标识、日志和终态属于同一次构建。"""
import json
import os
import subprocess
import sys
import tempfile
import threading
import time
from datetime import datetime

import code_core as code


def run_path(cache, run_id, suffix):
    return os.path.join(code._cache_dir({"cache": cache}, "index", "runs"), run_id + suffix)


def write_json(path, value):
    fd, tmp = tempfile.mkstemp(dir=os.path.dirname(path))
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as stream:
            json.dump(value, stream)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(tmp, path)
    finally:
        if os.path.exists(tmp):
            os.unlink(tmp)


def read_json(path):
    with open(path, encoding="utf-8") as stream:
        return json.load(stream)


def launch(cfg, job, force):
    options = ["--force"] if force else []
    metadata = run_path(cfg["cache"], job["run_id"], ".json")
    log = run_path(cfg["cache"], job["run_id"], ".log")
    state = dict(job, status="starting", pid=None, log=log, started=datetime.now().isoformat(timespec="seconds"))
    write_json(metadata, state)
    write_json(code._index_file(cfg, job["name"]), state)
    detach = ({"creationflags": subprocess.DETACHED_PROCESS | subprocess.CREATE_NEW_PROCESS_GROUP}
              if os.name == "nt" else {"start_new_session": True})
    with open(log, "wb") as output:
        try:
            argv = code.gitnexus_argv(cfg, "analyze", "--index-only", *options, "--name", job["name"], job["worktree"])
            proc = subprocess.Popen([sys.executable, os.path.abspath(__file__), metadata, *argv],
                                    stdin=subprocess.DEVNULL, stdout=output, stderr=subprocess.STDOUT,
                                    env=code._gitnexus_env(cfg), cwd=job["worktree"], **detach)
        except (OSError, code.core.ElkError) as exc:
            output.write(str(exc).encode("utf-8", errors="replace"))
            state.update(status="failed", deadline=0)
            write_json(metadata, state)
            write_json(code._index_file(cfg, job["name"]), state)
            raise
    threading.Thread(target=proc.wait, daemon=True).start()


def run(metadata, command):
    state = read_json(metadata)
    cfg = {"cache": state["cache"]}
    current = code._index_file(cfg, state["name"])
    lock = "wt-" + state["name"]
    try:
        with code._Lock(cfg, lock):
            if time.time() >= state["deadline"] or read_json(current).get("run_id") != state["run_id"]:
                raise RuntimeError("启动记录已过期或被替换")
            state.update(pid=os.getpid(), status="running")
            write_json(metadata, state)
            write_json(current, state)
        completed = subprocess.run(command, cwd=state["worktree"])
        if completed.returncode:
            raise RuntimeError("GitNexus 退出码 %s" % completed.returncode)
        indexed = read_json(os.path.join(state["worktree"], ".gitnexus", "meta.json"))
        if indexed.get("lastCommit") != state["commit"]:
            raise RuntimeError("索引提交与任务目标不符")
        state["status"] = "success"
    except Exception as exc:
        print(str(exc), file=sys.stderr, flush=True)
        state["status"] = "failed"
    finally:
        with code._Lock(cfg, lock):
            write_json(metadata, state)
            if os.path.isfile(current) and read_json(current).get("run_id") == state["run_id"]:
                write_json(current, state)


if __name__ == "__main__":
    run(sys.argv[1], sys.argv[2:])
