"""总览的后台快照、采集任务和服务运行状态。"""
from contextlib import closing, nullcontext
import os
import pathlib
import sqlite3
from admin_storage import collect as _collect_storage_snapshot
import threading
import time
from datetime import datetime
import admin_members
import admin_tasks
import code_core as code
import diag
import elk_core as core
import repo_sync

from admin_audit import query_call_logs
from admin_auth import resolve_admin_origins


def _collect_calls_24h_snapshot():
    res = query_call_logs(hours=24, page=1, page_size=10)
    return {
        "coverage": res["coverage"],
        "summary": res["summary"],
        "by_cat": res["by_cat"][:6],
        "by_tool": res["by_tool"][:8],
        "by_user": res["by_user"][:8],
        "by_env": res["by_env"][:8],
        "latency_buckets": res["latency_buckets"],
        "trend": res["trend"],
        "slow_calls": res["slow_calls"][:8],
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
            first_line = (str(e).splitlines() or [type(e).__name__])[0]
            items.append({
                "env": name, "production": False, "default": name == default_env,
                "status": "error", "ms": int((time.monotonic() - t0) * 1000),
                "detail": diag._mask_text(first_line[:200]),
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
        self._gen = 0
        self._slots = {
            "storage": {"ttl": 300, "fn": _collect_storage_snapshot},
            "calls_24h": {"ttl": 30, "fn": _collect_calls_24h_snapshot},
            "elk_connectivity": {"ttl": 300, "fn": _collect_elk_connectivity_snapshot},
        }
        for s in self._slots.values():
            s.update(data=None, collected_at=None, collected_ts=0.0, error=None, error_at=None, refreshing=False, pending=False)

    def get(self, key, trigger_refresh=True, force=False):
        with self._lock:
            slot = self._slots[key]
            now = time.time()
            age = (now - slot["collected_ts"]) if slot["collected_ts"] else None
            expired = (age is None) or (age > slot["ttl"])
            need_refresh = (force or expired) and trigger_refresh
            if need_refresh:
                if not slot["refreshing"]:
                    slot["refreshing"] = True
                    slot["pending"] = False
                    threading.Thread(target=self._run, args=(key, self._gen), name="admin-snap-" + key, daemon=True).start()
                elif force:
                    slot["pending"] = True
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

    def _run(self, key, gen):
        while True:
            with self._lock:
                if gen != self._gen:
                    return
                fn = self._slots[key]["fn"]
            try:
                data = fn()
                ts = time.time()
                with self._lock:
                    if gen != self._gen:
                        return
                    slot = self._slots[key]
                    slot["data"] = data
                    slot["collected_ts"] = ts
                    slot["collected_at"] = datetime.fromtimestamp(ts).strftime("%Y-%m-%d %H:%M:%S")
                    slot["error"] = None
                    slot["error_at"] = None
                    if slot.get("pending"):
                        slot["pending"] = False
                        continue
                    slot["refreshing"] = False
                    return
            except Exception as e:  # noqa: BLE001
                with self._lock:
                    if gen != self._gen:
                        return
                    slot = self._slots[key]
                    slot["error"] = diag._mask_text(str(e))[:240]
                    slot["error_at"] = time.time()
                    if slot.get("pending"):
                        slot["pending"] = False
                        continue
                    slot["refreshing"] = False
                    return

    def invalidate(self, key):
        with self._lock:
            slot = self._slots[key]
            slot["collected_ts"] = 0.0
            if key == "elk_connectivity":
                slot["data"] = None
                slot["collected_at"] = None
                slot["error"] = None
                slot["error_at"] = None
            if slot["refreshing"]:
                slot["pending"] = True

    def remove_worktrees(self, names):
        if not names:
            return
        name_set = set(names)
        with self._lock:
            slot = self._slots["storage"]
            data = slot.get("data")
            if isinstance(data, dict) and isinstance(data.get("worktrees"), list):
                kept = [w for w in data["worktrees"] if w.get("name") not in name_set]
                if len(kept) != len(data["worktrees"]):
                    new_data = dict(data)
                    new_data["worktrees"] = kept
                    new_data["worktrees_bytes"] = sum(w.get("size", 0) for w in kept)
                    new_data["worktrees_code_bytes"] = sum(w.get("source_bytes", 0) for w in kept)
                    new_data["worktrees_index_bytes"] = sum(w.get("index_bytes", 0) for w in kept)
                    counts = dict.fromkeys(("fresh", "stale", "building", "failed", "missing", "residue"), 0)
                    for w in kept:
                        st = w.get("state")
                        counts[st] = counts.get(st, 0) + 1
                    counts["total"] = len(kept)
                    new_data["worktree_counts"] = counts
                    new_data["expired_count"] = sum(1 for w in kept if w.get("expired"))
                    new_data["reclaimable_bytes"] = sum(w.get("size", 0) for w in kept if w.get("expired"))
                    new_data["top_worktrees"] = [
                        {
                            "name": w.get("name"),
                            "size": w.get("size", 0),
                            "state": w.get("state"),
                            "kind": w.get("kind"),
                            "idle_days": round(w.get("idle_days", 0), 1),
                            "expired": bool(w.get("expired")),
                        }
                        for w in kept[:5]
                    ]
                    slot["data"] = new_data
            slot["collected_ts"] = 0.0
            if slot["refreshing"]:
                slot["pending"] = True

    def reset(self):
        with self._lock:
            self._gen += 1
            for s in self._slots.values():
                s.update(data=None, collected_at=None, collected_ts=0.0, error=None, error_at=None, refreshing=False, pending=False)


SNAPSHOTS = SnapshotManager()


def _unified_cert():
    try:
        import unified_config
        return bool(unified_config.is_enabled() and unified_config.get_http_settings().get("cert"))
    except ImportError:
        return False


def _lightweight_members_summary(http_mod):
    empty = {"total": 0, "enabled": 0, "disabled": 0, "prod": 0, "code": 0, "admin": 0}
    store = getattr(http_mod, "TOKENS", None)
    if store is None:
        return empty
    try:
        lock = getattr(store, "lock", None)
        with lock if lock is not None else nullcontext():
            try:
                doc, other = admin_members.sources(http_mod)
                records = [r for r, _ in other] + list(admin_members.rows(doc) or [])
            except (AttributeError, OSError, ValueError, TypeError, KeyError):
                items = getattr(store, "items", None)
                if not isinstance(items, (list, tuple)):
                    return empty
                records = list(items)
    except Exception:  # noqa: BLE001
        return empty

    total = enabled = disabled = prod = code_cnt = admin_cnt = 0
    for r in records:
        if not isinstance(r, dict):
            continue
        fl = admin_members.flags(r)
        total += 1
        if fl["disabled"]:
            disabled += 1
        else:
            enabled += 1
            if fl["prod"]:
                prod += 1
            if fl["code"]:
                code_cnt += 1
            if fl["admin"]:
                admin_cnt += 1
    return {
        "total": total,
        "enabled": enabled,
        "disabled": disabled,
        "prod": prod,
        "code": code_cnt,
        "admin": admin_cnt,
    }


def _lightweight_tasks_summary():
    empty = {"running": 0, "queued": 0, "success_24h": 0, "failed_24h": 0}
    try:
        path = admin_tasks._db_path()
    except (OSError, ValueError, code.core.ElkError):
        return empty
    if not path or not os.path.isfile(path):
        return empty
    cutoff = time.time() - 86400
    uri = pathlib.Path(os.path.abspath(path)).as_uri() + "?mode=ro"
    try:
        with closing(sqlite3.connect(uri, uri=True, timeout=0.5)) as db:
            row = db.execute(
                """SELECT
                    COALESCE(SUM(CASE WHEN status='running' THEN 1 ELSE 0 END), 0),
                    COALESCE(SUM(CASE WHEN status='queued' THEN 1 ELSE 0 END), 0),
                    COALESCE(SUM(CASE WHEN status='success' AND created >= ? THEN 1 ELSE 0 END), 0),
                    COALESCE(SUM(CASE WHEN status='failed' AND created >= ? THEN 1 ELSE 0 END), 0)
                FROM tasks""",
                (cutoff, cutoff),
            ).fetchone()
    except (sqlite3.Error, OSError):
        return empty
    if not row:
        return empty
    return {
        "running": int(row[0] or 0),
        "queued": int(row[1] or 0),
        "success_24h": int(row[2] or 0),
        "failed_24h": int(row[3] or 0),
    }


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
    sources = repo_sync.configured_sources()
    statuses = [repo_sync.read_status(source) or {} for source in sources]
    ccfg = code.load_code_config()
    return {
        "server": {
            "name": http_mod.mcp.SERVER_INFO["name"],
            "version": http_mod.mcp.SERVER_INFO["version"],
            "pid": os.getpid(),
            "host": http_mod.HOST,
            "port": server_port or http_mod.PORT,
            "scheme": "https" if (os.environ.get("ELK_HTTP_CERT") or _unified_cert()) else "http",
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
                "enabled": bool(sources),
                "interval_sec": sources[0]["interval"] if sources else 0,
                "running": any(status.get("running") for status in statuses),
                "last_finished": max((s["finished"] for s in statuses if s.get("finished")), default=None),
                "next_run": min((s["next_run"] for s in statuses if s.get("next_run")), default=None),
                "last_error": next((s["error"] for s in statuses if s.get("error")), None),
                "total_projects": sum(s.get("total", 0) for s in statuses) if any(statuses) else None,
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
        "members_summary": _lightweight_members_summary(http_mod),
        "tasks_summary": _lightweight_tasks_summary(),
    }
