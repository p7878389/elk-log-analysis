"""运维日志白名单、文件枚举和有界尾读。"""
from collections import deque
import json
import os
import re
from datetime import datetime
import code_core as code
import diag


SAFE_INDEX_LOG = re.compile(r"^[A-Za-z0-9_.@+-]+\.log$")
MAX_TAIL_BYTES = 2 * 1024 * 1024
MAX_GREP_BYTES = 64 * 1024 * 1024
MAX_LINE_CHARS = 8192


def _clip_line(line):
    text = line.rstrip("\r\n")
    if len(text) > MAX_LINE_CHARS:
        return text[:MAX_LINE_CHARS] + "…(已截断)"
    return text


def _iter_bounded_lines(stream, max_chars=MAX_LINE_CHARS):
    """按有界内存流式读取文本行，避免超长单行或纯 \\r 进度输出撑爆内存。"""
    while True:
        chunk = stream.readline(max_chars + 1)
        if not chunk:
            break
        if len(chunk) > max_chars and not chunk.endswith(("\n", "\r")):
            yield chunk[:max_chars] + "…(已截断)"
            # 跳过该超长行剩余部分，避免整行缓存在内存中
            while True:
                extra = stream.readline(65536)
                if not extra or extra.endswith(("\n", "\r")):
                    break
        else:
            yield chunk.rstrip("\r\n")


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
            start_pos = max(0, st.st_size - MAX_GREP_BYTES)
            with open(path, encoding="utf-8", errors="replace") as f:
                if start_pos:
                    f.seek(start_pos)
                    f.readline()  # 丢弃从字节偏移中间截断的首行片段
                for line in _iter_bounded_lines(f):
                    if kw in line.lower():
                        total_matched += 1
                        tail.append(line)
            truncated = bool(start_pos or total_matched > lines)
        else:
            with open(path, "rb") as f:
                pos = f.seek(0, os.SEEK_END)
                blocks = []
                breaks = 0
                read_bytes = 0
                while pos and breaks <= lines and read_bytes < MAX_TAIL_BYTES:
                    size = min(pos, 65536, MAX_TAIL_BYTES - read_bytes)
                    pos -= size
                    f.seek(pos)
                    block = f.read(size)
                    blocks.append(block)
                    read_bytes += len(block)
                    breaks += block.count(b"\n")
            entries = b"".join(reversed(blocks)).decode("utf-8", "replace").splitlines()
            if pos and len(entries) > 1:
                entries = entries[1:]
            tail = [_clip_line(ln) for ln in entries[-lines:]]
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
