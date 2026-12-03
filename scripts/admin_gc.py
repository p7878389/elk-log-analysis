"""短期 GC 预览，按确认子集和原目录身份清理。"""
import math
import os
import stat
import threading
import time
import uuid

import admin_audit
import admin_overview
from admin_storage import directory_version
import code_core as code
from admin_members import RequestError

_lock = threading.Lock()
_previews = {}


def inspect(cfg, root, entry, days, exact_days):
    path = os.path.join(root, entry)
    st = os.lstat(path)
    if not stat.S_ISDIR(st.st_mode):
        return None, "非缓存目录"
    name = entry.split(".stale-")[0]
    limit = exact_days if code.EXACT_SUFFIX.search(name) else days
    age = code._lease_age(cfg, name)
    if age is not None and age < cfg["lease"]:
        return None, "租约保护中"
    if limit <= 0 or time.time() - code._last_used(cfg, path, name) < limit * 86400:
        return None, "未超过闲置阈值"
    if code.worktree_protected(cfg, name):
        return None, "正在构建索引或索引状态异常"
    if ".stale-" not in entry:
        try:
            st_idx = code.index_state(cfg, path, name)["state"]
        except (OSError, ValueError, code.core.ElkError):
            return None, "索引状态异常"
        if st_idx in ("building", "unknown"):
            return None, "正在构建索引" if st_idx == "building" else "索引状态异常"
    return (st.st_dev, st.st_ino, st.st_ctime_ns), None


def preview(actor, data):
    if set(data) - {"dry_run", "days", "exact_days"}:
        raise RequestError(400, "预览参数无效")
    cfg = code.load_code_config()
    root = code._cache_dir(cfg, "worktrees")
    limits = (data.get("days", cfg["gc_days"]), data.get("exact_days", cfg["gc_exact_days"]))
    if any(type(x) not in (int, float) or not math.isfinite(x) or x < 0 for x in limits):
        raise RequestError(400, "闲置天数须为非负数")
    candidates = {}
    for entry in sorted(os.listdir(root)):
        try:
            identity, reason = inspect(cfg, root, entry, *limits)
            if not reason:
                candidates[entry] = (identity, code._du(os.path.join(root, entry)))
        except (OSError, ValueError, code.core.ElkError):
            continue
    key = uuid.uuid4().hex
    now = time.monotonic()
    with _lock:
        for old in list(_previews):
            if _previews[old][0] <= now:
                del _previews[old]
        _previews[key] = (now + 600, actor, cfg, root, limits, candidates)
    return {"preview_id": key, "expires_in": 600, "days": limits[0], "exact_days": limits[1],
            "items": [{"name": n, "bytes": item[1]} for n,item in candidates.items()]}


def confirmed(actor, data):
    if set(data) - {"preview_id", "names", "dry_run"} or data.get("dry_run", False) is not False:
        raise RequestError(400, "阈值变化后须重新预览")
    key, names = data.get("preview_id"), data.get("names")
    if not isinstance(key, str) or not isinstance(names, list) or not names or not all(isinstance(n,str) for n in names):
        raise RequestError(400, "请提交预览 ID 和确认的候选名称")
    with _lock:
        snapshot = _previews.get(key)
    if not snapshot or snapshot[0] <= time.monotonic() or snapshot[1] != actor:
        raise RequestError(409, "预览已失效，请重新预览")
    _, _, cfg, root, limits, candidates = snapshot
    if not set(names).issubset(candidates):
        raise RequestError(400, "确认清单超出预览范围")
    names = sorted(set(names))

    def execute():
        if time.monotonic() >= snapshot[0]:
            raise RequestError(409, "排队期间预览已过期，请重新预览")
        result = {"deleted": [], "skipped": [], "failed": [], "warnings": [], "bytes": 0}
        for entry in names:
            name = entry.split(".stale-")[0]
            path = os.path.join(root, entry)
            try:
                with code._Lock(cfg, "wt-" + name):
                    identity, reason = inspect(cfg, root, entry, *limits)
                    if reason or identity != candidates[entry][0]:
                        result["skipped"].append({"name": entry, "reason": reason or "目录已变更"})
                        continue
                    size = code._du(path)
                    if ".stale-" in entry:
                        code.remove_stale_dir(cfg, path)
                    else:
                        code._remove_worktree(cfg, path, name)
                    if os.path.lexists(path):
                        raise OSError("目录删除失败")
                    result["deleted"].append(entry)
                    result["bytes"] += size
                    try:
                        code._gc_log(cfg, "管理清理 %s (%d bytes)" % (entry, size))
                    except OSError as exc:
                        result["warnings"].append({"name": entry, "reason": "清理日志写入失败：%s" % exc})
            except FileNotFoundError:
                result["skipped"].append({"name":entry, "reason":"目录已消失"})
            except Exception as exc:
                result["failed"].append({"name":entry,"reason":str(exc)})
        if result["deleted"]:
            admin_overview.SNAPSHOTS.remove_worktrees(result["deleted"])
        return result
    return [key, names], execute

def remove_one(actor, data):
    name, version = data.get("name"), data.get("version")
    target_label = name if isinstance(name, str) and name else "(invalid)"
    try:
        if (not isinstance(name, str) or not name or name in (".", "..") or
                any(c in name for c in ("/", "\\", ":", "\x00")) or not isinstance(version, str)):
            raise RequestError(400, "须提交缓存目录名与所见版本")
        cfg = code.load_code_config()
        base = code._cache_dir(cfg, "worktrees")
        path = os.path.join(base, name)
        canonical = name.split(".stale-")[0]
        with code._Lock(cfg, "wt-" + canonical):
            if not os.path.lexists(path):
                raise RequestError(404, "目录已不存在")
            st = os.lstat(path)
            if not stat.S_ISDIR(st.st_mode) or version != directory_version(st):
                raise RequestError(409, "目录已变更，请刷新")
            if code.worktree_protected(cfg, canonical):
                raise RequestError(409, "租约或索引构建保护中")
            if name != canonical or not os.path.lexists(os.path.join(path, ".git")):
                code.remove_stale_dir(cfg, path)
            else:
                if not os.path.isfile(os.path.join(path, ".git")):
                    raise RequestError(409, "目标不是已登记的缓存 worktree")
                dirty = code.git(path, "status", "--porcelain", check=False)
                if dirty.returncode or dirty.stdout.strip():
                    raise RequestError(409, "工作树状态无法确认或含有改动")
                code._remove_worktree(cfg, path, canonical)
            if os.path.lexists(path):
                raise OSError("删除后目录仍存在")
    except Exception as exc:
        admin_audit.write_admin_audit(actor, "storage.delete", target_label, False, detail=str(exc), fail_closed=False)
        raise
    warning = admin_audit.write_admin_audit(actor, "storage.delete", name, True, fail_closed=False)
    admin_overview.SNAPSHOTS.remove_worktrees([name])
    return {"name": name, "deleted": True, "audit_warning": warning}
