"""管理员控制台的静态资源和 HTTP 路由。"""
import os
import urllib.parse
import sqlite3
import admin_tasks
import admin_maintenance

from admin_auth import (
    AuthRateLimiter, FORBIDDEN_WRITE_LIMITER, LOOPBACK_HOSTS, RATE_LIMITER,
    authenticate_admin, check_write_origin, client_ip,
    normalize_origin, resolve_admin_origins, _tokens_writable_info,
)
from admin_audit import (
    AUDIT_LOG_BACKUPS, AUDIT_LOG_MAX, AuditWriteError, admin_audit_path, query_call_logs, read_admin_audit, write_admin_audit,
)
from admin_logs import SAFE_INDEX_LOG, list_op_logs, read_op_log
from admin_overview import (
    SNAPSHOTS, SnapshotManager, _collect_elk_connectivity_snapshot, _lightweight_server_info,
)

__all__ = [
    "API_SECURITY_HEADERS",
    "AUDIT_LOG_BACKUPS",
    "AUDIT_LOG_MAX",
    "AuditWriteError",
    "AuthRateLimiter",
    "CONTENT_TYPES",
    "CSP_HEADER",
    "FORBIDDEN_WRITE_LIMITER",
    "LOOPBACK_HOSTS",
    "RATE_LIMITER",
    "SAFE_INDEX_LOG",
    "SNAPSHOTS",
    "STATIC_SECURITY_HEADERS",
    "SnapshotManager",
    "UI_DIR",
    "_collect_elk_connectivity_snapshot",
    "_lightweight_server_info",
    "_tokens_writable_info",
    "admin_audit_path",
    "authenticate_admin",
    "check_write_origin",
    "client_ip",
    "handle_api",
    "list_op_logs",
    "normalize_origin",
    "query_call_logs",
    "read_admin_audit",
    "read_op_log",
    "resolve_admin_origins",
    "serve_static",
    "write_admin_audit",
]


UI_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "ui")


CSP_HEADER = (
    "default-src 'self'; script-src 'self'; style-src 'self'; "
    "img-src 'self' data:; object-src 'none'; frame-ancestors 'none'; base-uri 'self'"
)
API_SECURITY_HEADERS = {
    "Cache-Control": "no-store",
    "X-Content-Type-Options": "nosniff",
    "Referrer-Policy": "no-referrer",
}
STATIC_SECURITY_HEADERS = {
    "Content-Security-Policy": CSP_HEADER,
    "X-Content-Type-Options": "nosniff",
    "Referrer-Policy": "no-referrer",
    "X-Frame-Options": "DENY",
    "Cache-Control": "no-cache",
}
CONTENT_TYPES = {
    ".html": "text/html",
    ".css": "text/css",
    ".js": "application/javascript",
    ".svg": "image/svg+xml",
    ".json": "application/json",
    ".woff2": "font/woff2",
    ".png": "image/png",
    ".ico": "image/x-icon",
}


def serve_static(handler, raw_path):
    path = raw_path.split("?", 1)[0]
    if path in ("/admin", "/admin/"):
        rel = "index.html"
    elif path.startswith("/admin/"):
        rel = urllib.parse.unquote(path[len("/admin/"):])
    else:
        return handler._send(404)
    if not rel or "\x00" in rel or ".." in rel or "\\" in rel or rel.startswith("/") or os.path.isabs(rel):
        return handler._send(404)
    parts = rel.split("/")
    if any(not seg or seg.startswith(".") for seg in parts):
        return handler._send(404)
    ui_root = os.path.realpath(UI_DIR)
    cur = ui_root
    for seg in parts:
        cur = os.path.join(cur, seg)
        if os.path.islink(cur):
            return handler._send(404)
    target = os.path.realpath(cur)
    try:
        in_root = os.path.commonpath([ui_root, target]) == ui_root
    except ValueError:
        return handler._send(404)
    if not in_root or target == ui_root or not os.path.isfile(target):
        return handler._send(404)
    ext = os.path.splitext(target)[1].lower()
    ctype = CONTENT_TYPES.get(ext, "application/octet-stream")
    try:
        with open(target, "rb") as f:
            data = f.read()
    except OSError:
        return handler._send(500)
    return handler._send(200, data, ctype, headers=STATIC_SECURITY_HEADERS)


def _send_json(handler, status, payload, extra_headers=None):
    headers = dict(API_SECURITY_HEADERS)
    if extra_headers:
        headers.update(extra_headers)
    handler._send(status, payload, "application/json", headers=headers)


def _int_qs(qs, key, default):
    val = (qs.get(key) or [None])[0]
    if val is None or val == "":
        return default
    try:
        return int(val)
    except ValueError:
        return default


def handle_api(handler, http_mod, method, raw_path, body=b"", body_reader=None):
    """统一处理 /api/admin/* 请求。"""
    try:
        return _handle_api(handler, http_mod, method, raw_path, body=body, body_reader=body_reader)
    except Exception as exc:  # noqa: BLE001
        if body_reader is not None:
            handler.close_connection = True
        log_fn = getattr(http_mod, "log", None)
        if callable(log_fn):
            log_fn("管理接口异常 %s %s: %s" % (method, raw_path.split("?", 1)[0], exc))
        return _send_json(handler, 500, {"error": "管理接口处理失败"})


def _handle_api(handler, http_mod, method, raw_path, body=b"", body_reader=None):
    parsed = urllib.parse.urlsplit(raw_path)
    path = parsed.path.rstrip("/")
    qs = urllib.parse.parse_qs(parsed.query)

    endpoint = path[len("/api/admin"):]
    maintenance = endpoint in ("/tool", "/code/prepare", "/storage/index", "/repos/clone", "/tokens", "/tasks", "/storage/gc", "/storage/worktree", "/doctor", "/repos/sync") or endpoint.startswith(("/tokens/", "/tasks/"))
    auth = handler.headers.get("Authorization", "")
    bearer = auth[7:].strip() if auth[:7].lower() == "bearer " else ""

    # 1. 严格具名管理员鉴权（含 IP 401 限流，无视 NO_AUTH）
    user, err_code, err_msg, err_headers, _ = authenticate_admin(handler, http_mod)
    if err_code:
        if body_reader is not None:
            handler.close_connection = True
        if maintenance and method != "GET" and err_code == 403:
            tokens_store = getattr(http_mod, "TOKENS", None)
            member = tokens_store.lookup(bearer) if (bearer and tokens_store is not None) else None
            if member:
                limit_key = "forbid:" + member["name"]
                blocked, retry_after = FORBIDDEN_WRITE_LIMITER.check(limit_key)
                if blocked:
                    return _send_json(handler, 429, {"error": "无权限写请求过于频繁，请 %d 秒后重试" % retry_after},
                                      {"Retry-After": str(retry_after)})
                FORBIDDEN_WRITE_LIMITER.record_failure(limit_key)
                write_admin_audit(member["name"], endpoint, endpoint, False, detail=err_msg, fail_closed=False)
        return _send_json(handler, err_code, {"error": err_msg}, err_headers)

    # 2. 写接口严格同源校验
    origin_err = check_write_origin(handler, http_mod, method)
    if origin_err:
        if body_reader is not None:
            handler.close_connection = True
        if maintenance:
            write_admin_audit(user["name"], endpoint, endpoint, False, detail=origin_err, fail_closed=False)
        return _send_json(handler, 403, {"error": origin_err})

    if body_reader is not None:
        body, ok = body_reader()
        if not ok:
            return

    if maintenance:
        status, payload = admin_maintenance.dispatch(http_mod, user, bearer, method, endpoint, body)
        if status == 200 and payload.get("token"):
            origin = normalize_origin(handler.headers.get("Origin"))[1]
            payload["clients"] = admin_maintenance.client_configs(origin + http_mod.PATH)
        return _send_json(handler, status, payload)

    server_port = handler.server.server_address[1] if getattr(handler, "server", None) else None

    if method == "GET" and path == "/api/admin/me":
        origin_policy = resolve_admin_origins(http_mod, server_port=server_port)
        return _send_json(handler, 200, {
            "user": {
                "name": user["name"],
                "admin": bool(user.get("admin")),
                "prod": bool(user.get("prod")),
                "code": bool(user.get("code")),
            },
            "server_version": http_mod.mcp.SERVER_INFO["version"],
            "write_enabled": origin_policy["write_enabled"],
            "write_origin_source": origin_policy["source"],
            "write_origins": origin_policy["origins"],
            "write_hint": origin_policy["hint"],
            "tokens_storage": _tokens_writable_info(http_mod),
            "batch": 3,
        })

    if method == "GET" and path == "/api/admin/storage":
        refresh = (qs.get("refresh") or ["0"])[0] in ("1", "true", "yes")
        return _send_json(handler, 200, SNAPSHOTS.get("storage", force=refresh))

    if method == "GET" and path == "/api/admin/overview":
        force = (qs.get("refresh") or ["0"])[0] in ("1", "true", "yes")
        base = _lightweight_server_info(http_mod, server_port=server_port)
        base["snapshots"] = {
            "storage": SNAPSHOTS.get("storage", trigger_refresh=True, force=force),
            "calls_24h": SNAPSHOTS.get("calls_24h", trigger_refresh=True, force=force),
            "elk_connectivity": SNAPSHOTS.get("elk_connectivity", trigger_refresh=True, force=force),
        }
        storage = base["snapshots"]["storage"]
        if storage["data"]:
            storage["data"] = {k:v for k,v in storage["data"].items()
                               if k not in ("worktrees", "repositories", "partitions", "volumes", "runtime", "errors")}
        return _send_json(handler, 200, base)

    if method == "GET" and path == "/api/admin/logs/calls":
        hours_raw = (qs.get("hours") or [None])[0]
        hours = _int_qs(qs, "hours", None) if hours_raw else None
        days = _int_qs(qs, "days", 7)
        data = query_call_logs(
            days=days,
            hours=hours,
            since=(qs.get("since") or [None])[0],
            until=(qs.get("until") or [None])[0],
            user=(qs.get("user") or [None])[0],
            tool=(qs.get("tool") or [None])[0],
            env=(qs.get("env") or [None])[0],
            cat=(qs.get("cat") or [None])[0],
            ok=(qs.get("ok") or [None])[0],
            event_id=(qs.get("event_id") or [None])[0],
            page=_int_qs(qs, "page", 1),
            page_size=_int_qs(qs, "page_size", 50),
        )
        return _send_json(handler, 200, data)

    if method == "GET" and path == "/api/admin/logs/audit":
        try:
            admin_tasks.flush_for_audit()
        except (sqlite3.Error, OSError):
            return _send_json(handler, 503, {"error": "任务审计尚未同步，请稍后重试"})
        data = read_admin_audit(
            days=_int_qs(qs, "days", 30),
            actor=(qs.get("actor") or [None])[0],
            task_id=(qs.get("task_id") or [None])[0],
            action=(qs.get("action") or [None])[0],
            page=_int_qs(qs, "page", 1),
            page_size=_int_qs(qs, "page_size", 50),
        )
        return _send_json(handler, 200, data)

    if method == "GET" and path == "/api/admin/logs/files":
        return _send_json(handler, 200, {"files": list_op_logs()})

    if method == "GET" and path == "/api/admin/logs/file":
        name = (qs.get("name") or [""])[0]
        if not name:
            return _send_json(handler, 400, {"error": "缺少 name 参数"})
        data = read_op_log(name, lines=_int_qs(qs, "lines", 200), grep=(qs.get("grep") or [None])[0])
        if data is None:
            return _send_json(handler, 403, {"error": "不允许读取该日志文件（不在白名单中）"})
        return _send_json(handler, 200, data)

    return _send_json(handler, 404, {"error": "未知管理接口: %s %s" % (method, path)})
