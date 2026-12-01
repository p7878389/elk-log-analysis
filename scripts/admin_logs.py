"""运维日志白名单、文件枚举和有界尾读。"""
from collections import deque
import json
import os
import re
from datetime import datetime
import code_core as code
import diag


SAFE_INDEX_LOG = re.compile(r"^[A-Za-z0-9_.@+-]+\.log$")


def _resolve_op_log_path(name):
    """白名单解析运维日志绝对路径，防止路径穿越。"""
    if not name or not isinstance(name, str):
        return None
    ccfg = code.load_code_config()
    cache = code._cache_dir(ccfg)
    fixed = {
        "sync.log": os.path.join(cache, "repo-sync", "sync.log"),
        "gc.log": os.path.join(cache, "gc.log"),
        "gitnexus-mcp.log": os.path.join(cache, "gitnexus-mcp.log"),
    }
    if name in fixed:
        return fixed[name]
    if re.fullmatch(r"index/runs/[0-9a-f]{32}\.log", name):
        root = os.path.realpath(os.path.join(cache, "index"))
        candidate = os.path.join(root, *name.split("/")[1:])
        return candidate if os.path.realpath(candidate) == candidate else None
    if name.startswith("index/"):
        sub = name[len("index/"):]
        if not SAFE_INDEX_LOG.fullmatch(sub):
            return None
        idx_dir = os.path.realpath(code._cache_dir(ccfg, "index"))
        cand = os.path.realpath(os.path.join(idx_dir, sub))
        if os.path.dirname(cand) != idx_dir:
            return None
        job_file = os.path.join(idx_dir, sub[:-4]+".json")
        if os.path.isfile(job_file) and os.path.realpath(job_file)==job_file:
            try:
                with open(job_file, encoding="utf-8") as stream:
                    ident = json.load(stream).get("run_id")
                if isinstance(ident,str) and re.fullmatch("[0-9a-f]{32}",ident):
                    return _resolve_op_log_path("index/runs/"+ident+".log")
            except (OSError, ValueError):
                pass
        return cand
    return None


def list_op_logs():
    ccfg = code.load_code_config()
    cache = code._cache_dir(ccfg)
    entries = []
    for name in ("sync.log", "gc.log", "gitnexus-mcp.log"):
        p = _resolve_op_log_path(name)
        st = None
        try:
            st = os.stat(p) if p and os.path.exists(p) else None
        except OSError:
            st = None
        entries.append({
            "name": name,
            "exists": st is not None,
            "size": st.st_size if st else 0,
            "mtime": datetime.fromtimestamp(st.st_mtime).strftime("%Y-%m-%d %H:%M:%S") if st else None,
        })
    idx_dir = os.path.join(cache, "index")
    if os.path.isdir(idx_dir):
        files = os.listdir(idx_dir)
        names = {fn for fn in files if SAFE_INDEX_LOG.fullmatch(fn)}
        names.update(fn[:-5]+".log" for fn in files if fn.endswith(".json"))
        for fn in sorted(names):
            p = _resolve_op_log_path("index/"+fn)
            if not p:
                continue
            try:
                st = os.stat(p)
            except OSError:
                continue
            entries.append({
                "name": "index/" + fn,
                "exists": True,
                "size": st.st_size,
                "mtime": datetime.fromtimestamp(st.st_mtime).strftime("%Y-%m-%d %H:%M:%S"),
            })
    return entries


def read_op_log(name, lines=200, grep=None):
    path = _resolve_op_log_path(name)
    if not path:
        return None
    lines = max(1, min(2000, int(lines or 200)))
    if not os.path.exists(path):
        return {"file": name, "exists": False, "size": 0, "mtime": None,
                "total_matched": 0, "truncated": False, "lines": []}
    try:
        st = os.stat(path)
        kw = (grep or "").strip().lower()
        if kw:
            tail = deque(maxlen=lines)
            total_matched = 0
            with open(path, encoding="utf-8", errors="replace") as f:
                for line in f:
                    if kw in line.lower():
                        total_matched += 1
                        tail.append(line.rstrip("\r\n"))
            truncated = total_matched > lines
        else:
            with open(path, "rb") as f:
                pos = f.seek(0, os.SEEK_END)
                blocks = []
                breaks = 0
                while pos and breaks <= lines:
                    size = min(pos, 65536)
                    pos -= size
                    f.seek(pos)
                    block = f.read(size)
                    blocks.append(block)
                    breaks += block.count(b"\n")
            entries = b"".join(reversed(blocks)).decode("utf-8", "replace").splitlines()
            tail = entries[-lines:]
            truncated = bool(pos or len(entries) > lines)
            total_matched = None if pos else len(entries)
    except OSError as e:
        return {"file": name, "exists": True, "size": 0, "mtime": None,
                "error": str(e), "total_matched": 0, "truncated": False, "lines": []}
    masked = [diag._mask_text(ln) for ln in tail]
    return {
        "file": name,
        "exists": True,
        "size": st.st_size,
        "mtime": datetime.fromtimestamp(st.st_mtime).strftime("%Y-%m-%d %H:%M:%S"),
        "total_matched": total_matched,
        "truncated": truncated,
        "lines": masked,
    }
