"""总览的后台快照、采集任务和服务运行状态。"""
import os
import shutil
import threading
import time
from datetime import datetime
import code_core as code
import diag
import elk_core as core
import repo_sync

from admin_audit import query_call_logs
from admin_auth import resolve_admin_origins


def _collect_storage_snapshot():
    ccfg = code.load_code_config()
    cache = code._cache_dir(ccfg)
    wt_dir = code._cache_dir(ccfg, "worktrees")
    wt_total, wt_code_bytes, wt_idx_bytes = 0, 0, 0
    wt_counts = {"total": 0, "fresh": 0, "stale": 0, "building": 0, "failed": 0, "missing": 0, "residue": 0}
    for entry in sorted(os.listdir(wt_dir)):
        wt = os.path.join(wt_dir, entry)
        if not os.path.isdir(wt):
            continue
        size = code._du(wt)
        wt_total += size
        wt_counts["total"] += 1
        if ".stale-" in entry or not os.path.exists(os.path.join(wt, ".git")):
            wt_counts["residue"] += 1
            wt_code_bytes += size
            continue
        gn_dir = os.path.join(wt, ".gitnexus")
        idx_sz = code._du(gn_dir) if os.path.isdir(gn_dir) else 0
        wt_idx_bytes += idx_sz
        wt_code_bytes += max(0, size - idx_sz)
        st = code.index_state(ccfg, wt, entry)
        key = st.get("state") or "missing"
        wt_counts[key] = wt_counts.get(key, 0) + 1
    repos_bytes, repo_count = 0, 0
    if ccfg["roots"]:
        try:
            rmap = code.repo_map(ccfg)
            repo_count = len(rmap)
            for p in rmap.values():
                if os.path.isdir(p):
                    repos_bytes += code._du(p)
        except Exception:  # noqa: BLE001
            pass
    disk = shutil.disk_usage(cache)
    return {
        "cache_path": cache,
        "disk_total_bytes": disk.total,
        "disk_used_bytes": disk.used,
        "disk_free_bytes": disk.free,
        "disk_used_pct": round(100.0 * disk.used / disk.total, 1) if disk.total else 0.0,
        "worktrees_bytes": wt_total,
        "worktrees_code_bytes": wt_code_bytes,
        "worktrees_index_bytes": wt_idx_bytes,
        "repos_bytes": repos_bytes,
        "repo_count": repo_count,
        "worktree_counts": wt_counts,
        "gc_policy": {"branch_days": ccfg["gc_days"], "exact_days": ccfg["gc_exact_days"], "lease_sec": ccfg["lease"]},
    }


def _collect_calls_24h_snapshot():
    res = query_call_logs(hours=24, page=1, page_size=10)
    return {
        "coverage": res["coverage"],
        "summary": res["summary"],
        "by_cat": res["by_cat"][:6],
        "recent_incidents": res["recent_incidents"][:10],
    }


def _collect_elk_connectivity_snapshot():
    """仅探活非生产环境；生产环境永不自动探活，仅展示保护标记。"""
    cfg = core.load_config()
    envs = cfg.get("environments") or {}
    default_env = cfg.get("default_env")
    items = []
    ok_non_prod, total_non_prod, prod_count = 0, 0, 0
    for name, raw in envs.items():
        if raw.get("production"):
            prod_count += 1
            items.append({
                "env": name, "production": True, "default": name == default_env,
                "status": "protected_unprobed", "detail": "生产保护，不自动探活",
            })
            continue
        total_non_prod += 1
        env = core.get_env(cfg, name)
        t0 = time.monotonic()
        try:
            msg = core.op_ping(env, interactive=False)
            ok_non_prod += 1
            items.append({
                "env": name, "production": False, "default": name == default_env,
                "status": "ok", "ms": int((time.monotonic() - t0) * 1000), "detail": msg,
            })
        except Exception as e:  # noqa: BLE001
            items.append({
                "env": name, "production": False, "default": name == default_env,
                "status": "error", "ms": int((time.monotonic() - t0) * 1000),
                "detail": diag._mask_text(str(e).splitlines()[0][:200]),
            })
    return {
        "default_env": default_env,
        "total": len(envs),
        "non_prod_total": total_non_prod,
        "non_prod_ok": ok_non_prod,
        "prod_count": prod_count,
        "items": items,
    }


class SnapshotManager:
    """按需懒触发单飞后台快照：首屏零目录扫描、同一数据源同时最多 1 个后台采集线程。"""

    def __init__(self):
        self._lock = threading.Lock()
        self._slots = {
            "storage": {"ttl": 300, "fn": _collect_storage_snapshot},
            "calls_24h": {"ttl": 30, "fn": _collect_calls_24h_snapshot},
            "elk_connectivity": {"ttl": 300, "fn": _collect_elk_connectivity_snapshot},
        }
        for s in self._slots.values():
            s.update(data=None, collected_at=None, collected_ts=0.0, error=None, error_at=None, refreshing=False)

    def get(self, key, trigger_refresh=True, force=False):
        with self._lock:
            slot = self._slots[key]
            now = time.time()
            age = (now - slot["collected_ts"]) if slot["collected_ts"] else None
            expired = (age is None) or (age > slot["ttl"])
            need_refresh = (force or expired) and trigger_refresh
            if need_refresh and not slot["refreshing"]:
                slot["refreshing"] = True
                threading.Thread(target=self._run, args=(key,), name="admin-snap-" + key, daemon=True).start()
            if slot["data"] is None:
                status = "error" if slot["error"] else "unprobed"
            elif slot["error"] and (slot["error_at"] or 0) > slot["collected_ts"]:
                status = "stale"
            elif expired:
                status = "stale"
            else:
                status = "fresh"
            return {
                "status": status,
                "collected_at": slot["collected_at"],
                "ttl_sec": slot["ttl"],
                "refreshing": slot["refreshing"],
                "error": slot["error"],
                "data": slot["data"],
            }

    def _run(self, key):
        fn = self._slots[key]["fn"]
        try:
            data = fn()
            ts = time.time()
            with self._lock:
                slot = self._slots[key]
                slot["data"] = data
                slot["collected_ts"] = ts
                slot["collected_at"] = datetime.fromtimestamp(ts).strftime("%Y-%m-%d %H:%M:%S")
                slot["error"] = None
                slot["error_at"] = None
                slot["refreshing"] = False
        except Exception as e:  # noqa: BLE001
            with self._lock:
                slot = self._slots[key]
                slot["error"] = diag._mask_text(str(e))[:240]
                slot["error_at"] = time.time()
                slot["refreshing"] = False

    def reset(self):
        with self._lock:
            for s in self._slots.values():
                s.update(data=None, collected_at=None, collected_ts=0.0, error=None, error_at=None, refreshing=False)


SNAPSHOTS = SnapshotManager()


def _lightweight_server_info(http_mod, server_port=None):
    started_at = getattr(http_mod, "STARTED_AT", time.time())
    try:
        code_mtime = diag._code_mtime()
        code_stale = started_at < code_mtime
        code_mtime_str = datetime.fromtimestamp(code_mtime).strftime("%Y-%m-%d %H:%M:%S")
    except OSError:
        code_stale = False
        code_mtime_str = None
    origin_policy = resolve_admin_origins(http_mod, server_port=server_port)
    gn_state = dict(getattr(http_mod, "GN_STATE", {}))
    scfg = repo_sync.load_sync_config()
    sync_status = repo_sync.read_status(scfg) if scfg else None
    ccfg = code.load_code_config()
    return {
        "server": {
            "name": http_mod.mcp.SERVER_INFO["name"],
            "version": http_mod.mcp.SERVER_INFO["version"],
            "pid": os.getpid(),
            "host": http_mod.HOST,
            "port": server_port or http_mod.PORT,
            "scheme": "https" if os.environ.get("ELK_HTTP_CERT") else "http",
            "uptime_sec": max(0, int(time.time() - started_at)),
            "started_at": datetime.fromtimestamp(started_at).strftime("%Y-%m-%d %H:%M:%S"),
            "code_mtime": code_mtime_str,
            "code_stale": code_stale,
            "no_auth": bool(http_mod.NO_AUTH),
            "disabled_tools": sorted(http_mod.DISABLED),
            "max_body": http_mod.MAX_BODY,
            "admin_origin": origin_policy["origins"],
            "admin_origin_source": origin_policy["source"],
            "write_enabled": origin_policy["write_enabled"],
            "write_hint": origin_policy["hint"],
        },
        "gitnexus": {
            "enabled": bool(http_mod.GITNEXUS),
            "port": http_mod.GN_PORT,
            "pid": gn_state.get("pid"),
            "restarts": gn_state.get("restarts", 0),
            "started_at": gn_state.get("started_at"),
            "error": gn_state.get("error"),
        },
        "schedulers": {
            "repo_sync": {
                "enabled": scfg is not None,
                "interval_sec": scfg["interval"] if scfg else 0,
                "running": bool(sync_status and sync_status.get("running")),
                "last_finished": sync_status.get("finished") if sync_status else None,
                "next_run": sync_status.get("next_run") if sync_status else None,
                "last_error": sync_status.get("error") if sync_status else None,
                "total_projects": sync_status.get("total") if sync_status else None,
            },
            "worktree_refresh": {
                "enabled": bool(ccfg["roots"] and ccfg["refresh_interval"] > 0),
                "interval_sec": ccfg["refresh_interval"],
            },
            "on_demand_clones": repo_sync.on_demand_jobs(),
            "gc": {
                "branch_days": ccfg["gc_days"],
                "exact_days": ccfg["gc_exact_days"],
                "lease_sec": ccfg["lease"],
            },
        },
    }
