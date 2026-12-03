"""管理员控制台的静态资源和 HTTP 路由。"""
import json
import os
import urllib.parse
import sqlite3
import admin_tasks
import admin_maintenance
import admin_users

from admin_auth import (
    AuthRateLimiter, FORBIDDEN_WRITE_LIMITER, LOOPBACK_HOSTS, RATE_LIMITER,
    SESSION_COOKIE_NAME, authenticate_admin, build_session_cookie,
    check_auth_origin, check_write_origin, client_ip, is_non_public_host, is_secure_request,
    normalize_origin, parse_session_cookie, resolve_admin_origins,
    resolve_mcp_base_url, _tokens_writable_info,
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


def _gitnexus_enabled(http_mod):
    if bool(getattr(http_mod, "GITNEXUS", False)) or bool(getattr(http_mod, "GITNEXUS_MCP", False)):
        return True
    try:
        import unified_config
        if unified_config.is_enabled():
            return bool(unified_config.get_http_settings().get("gitnexus_mcp"))
    except ImportError:
        pass
    return (os.environ.get("ELK_GITNEXUS_MCP") or "").lower() in ("1", "true", "yes")


def _issue_session_login_response(handler, http_mod, user, ip, audit_action, server_port=None):
    plain_sid, sid_sha, ttl = admin_users.create_session(
        user["username"],
        session_version=user.get("session_version", ""),
        ip=ip,
        user_agent=handler.headers.get("User-Agent", ""),
    )
    user["auth_mode"] = "session"
    user["session_sha256"] = sid_sha
    write_admin_audit(user["name"], audit_action, user["name"], True, detail="ip=" + ip, fail_closed=False)
    cookie_hdr = build_session_cookie(plain_sid, ttl, secure=is_secure_request(handler, http_mod))
    return _send_json(
        handler,
        200,
        _build_me_payload(handler, http_mod, user, server_port=server_port),
        {"Set-Cookie": cookie_hdr},
    )


def _build_me_payload(handler, http_mod, user, server_port=None):
    origin_policy = resolve_admin_origins(http_mod, server_port=server_port)
    return {
        "user": {
            "name": user["name"],
            "admin": bool(user.get("admin")),
            "prod": bool(user.get("prod")),
            "code": bool(user.get("code")),
        },
        "auth_mode": user.get("auth_mode") or "bearer",
        "must_change_password": bool(user.get("must_change_password")),
        "session_ttl_sec": admin_users.get_session_ttl(),
        "mcp_base_url": resolve_mcp_base_url(handler, http_mod, server_port=server_port),
        "gitnexus_enabled": _gitnexus_enabled(http_mod),
        "server_version": http_mod.mcp.SERVER_INFO["version"],
        "write_enabled": origin_policy["write_enabled"],
        "write_origin_source": origin_policy["source"],
        "write_origins": origin_policy["origins"],
        "write_hint": origin_policy["hint"],
        "tokens_storage": _tokens_writable_info(http_mod),
        "batch": 3,
    }


def _parse_json_object(body):
    if not body:
        return {}, None
    try:
        data = json.loads(body.decode("utf-8"))
    except (ValueError, UnicodeDecodeError):
        return None, "请求体不是合法 JSON"
    if not isinstance(data, dict):
        return None, "请求体必须是 JSON 对象"
    return data, None


def _handle_api(handler, http_mod, method, raw_path, body=b"", body_reader=None):
    parsed = urllib.parse.urlsplit(raw_path)
    path = parsed.path.rstrip("/")
    qs = urllib.parse.parse_qs(parsed.query)

    endpoint = path[len("/api/admin"):]
    server_port = handler.server.server_address[1] if getattr(handler, "server", None) else None

    # 0. 登录态公开/预鉴权接口（/auth/status, /auth/setup, /auth/login, /auth/logout）
    if endpoint == "/auth/status":
        if method != "GET":
            if body_reader is not None:
                handler.close_connection = True
            return _send_json(handler, 405, {"error": "仅支持 GET"}, {"Allow": "GET"})
        configured = admin_users.has_configured_users(http_mod=http_mod)
        origin_policy = resolve_admin_origins(http_mod, server_port=server_port)
        return _send_json(handler, 200, {
            "server_version": http_mod.mcp.SERVER_INFO["version"],
            "configured": configured,
            "setup_required": not configured,
            "session_ttl_sec": admin_users.get_session_ttl(),
            "write_enabled": origin_policy["write_enabled"],
            "write_hint": origin_policy["hint"],
            "config_storage": _tokens_writable_info(http_mod),
        })

    if endpoint == "/auth/setup":
        if method != "POST":
            if body_reader is not None:
                handler.close_connection = True
            return _send_json(handler, 405, {"error": "仅支持 POST"}, {"Allow": "POST"})
        origin_err = check_auth_origin(handler, http_mod) or check_write_origin(handler, http_mod, method)
        if origin_err:
            if body_reader is not None:
                handler.close_connection = True
            return _send_json(handler, 403, {"error": origin_err})
        if body_reader is not None:
            body, ok = body_reader()
            if not ok:
                return
        data, parse_err = _parse_json_object(body)
        if parse_err:
            return _send_json(handler, 400, {"error": parse_err})
        raw_token = data.get("setup_token")
        raw_user = data.get("username")
        raw_pass = data.get("password")
        if (not isinstance(raw_token, str) or not raw_token.strip()
                or not isinstance(raw_user, str) or not raw_user.strip()
                or not isinstance(raw_pass, str) or not raw_pass):
            return _send_json(handler, 400, {"error": "请完整填写 Setup Token、管理员用户名与密码"})
        username = raw_user.strip()
        ip = client_ip(handler)
        blocked, retry_after = admin_users.LOGIN_RATE_LIMITER.check(ip, username)
        if blocked:
            write_admin_audit(username, "auth.setup", username, False, detail="初始化限流 ip=%s" % ip, fail_closed=False)
            return _send_json(
                handler,
                429,
                {"error": "尝试次数过多，请 %d 秒后重试" % retry_after, "retry_after": retry_after},
                {"Retry-After": str(retry_after)},
            )
        status_code, err_msg, user = admin_users.complete_initial_setup(
            raw_token, username, raw_pass, http_mod=http_mod,
        )
        if status_code == "already_configured":
            return _send_json(handler, 409, {"error": err_msg})
        if status_code == "invalid_token":
            admin_users.LOGIN_RATE_LIMITER.record_failure(ip, username)
            write_admin_audit(username, "auth.setup", username, False, detail="Setup Token 无效 ip=%s" % ip, fail_closed=False)
            return _send_json(handler, 403, {"error": err_msg})
        if status_code == "invalid_input":
            return _send_json(handler, 400, {"error": err_msg})
        if status_code != "ok" or not user:
            return _send_json(handler, 503, {"error": err_msg or "初始化失败"})
        return _issue_session_login_response(handler, http_mod, user, ip, "auth.setup", server_port=server_port)

    if endpoint == "/auth/login":
        if method != "POST":
            if body_reader is not None:
                handler.close_connection = True
            return _send_json(handler, 405, {"error": "仅支持 POST"}, {"Allow": "POST"})
        origin_err = check_auth_origin(handler, http_mod)
        if origin_err:
            if body_reader is not None:
                handler.close_connection = True
            return _send_json(handler, 403, {"error": origin_err})
        if body_reader is not None:
            body, ok = body_reader()
            if not ok:
                return
        data, parse_err = _parse_json_object(body)
        if parse_err:
            return _send_json(handler, 400, {"error": parse_err})
        raw_user = data.get("username")
        raw_pass = data.get("password")
        if not isinstance(raw_user, str) or not isinstance(raw_pass, str) or not raw_user.strip() or not raw_pass:
            return _send_json(handler, 400, {"error": "请输入用户名和密码"})
        username = raw_user.strip()
        ip = client_ip(handler)
        blocked, retry_after = admin_users.LOGIN_RATE_LIMITER.check(ip, username)
        if blocked:
            write_admin_audit(username, "auth.login", username, False, detail="登录限流 ip=%s" % ip, fail_closed=False)
            return _send_json(
                handler,
                429,
                {"error": "登录失败次数过多，请 %d 秒后重试" % retry_after, "retry_after": retry_after},
                {"Retry-After": str(retry_after)},
            )
        user, reason, err_msg = admin_users.authenticate_password(username, raw_pass, http_mod=http_mod)
        if reason == "unconfigured":
            return _send_json(handler, 503, {"error": err_msg})
        if reason == "disabled":
            admin_users.LOGIN_RATE_LIMITER.record_failure(ip, username)
            write_admin_audit(username, "auth.login", username, False, detail=err_msg, fail_closed=False)
            return _send_json(handler, 403, {"error": err_msg})
        if reason != "ok" or not user:
            admin_users.LOGIN_RATE_LIMITER.record_failure(ip, username)
            write_admin_audit(username, "auth.login", username, False, detail="用户名或密码错误 ip=%s" % ip, fail_closed=False)
            return _send_json(handler, 401, {"error": err_msg or "用户名或密码错误"})
        return _issue_session_login_response(handler, http_mod, user, ip, "auth.login", server_port=server_port)

    if endpoint == "/auth/logout":
        if method != "POST":
            if body_reader is not None:
                handler.close_connection = True
            return _send_json(handler, 405, {"error": "仅支持 POST"}, {"Allow": "POST"})
        origin_err = check_auth_origin(handler, http_mod)
        if origin_err:
            if body_reader is not None:
                handler.close_connection = True
            return _send_json(handler, 403, {"error": origin_err})
        if body_reader is not None:
            _, ok = body_reader()
            if not ok:
                return
        cookie_token = parse_session_cookie(handler)
        if cookie_token:
            sess_user, sess_sha = admin_users.verify_session(cookie_token, http_mod=http_mod)
            admin_users.revoke_session(plain_token=cookie_token, token_sha256=sess_sha)
            if sess_user:
                write_admin_audit(sess_user["name"], "auth.logout", sess_user["name"], True, fail_closed=False)
        clear_cookie = build_session_cookie("", 0, secure=is_secure_request(handler, http_mod))
        return _send_json(handler, 200, {"ok": True}, {"Set-Cookie": clear_cookie})

    maintenance = endpoint in ("/elk/envs", "/elk/envs/test", "/gitlab/sources", "/gitlab/sources/test", "/tool", "/code/prepare", "/storage/index", "/repos/clone", "/tokens", "/tasks", "/storage/gc", "/storage/worktree", "/doctor", "/repos/sync") or endpoint.startswith(("/tokens/", "/tasks/", "/elk/envs/"))
    auth = handler.headers.get("Authorization", "")
    bearer = auth[7:].strip() if auth[:7].lower() == "bearer " else ""

    # 1. 严格具名管理员鉴权（Session Cookie 优先，兼容 Bearer Token，含 IP 401 限流，无视 NO_AUTH）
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

    # 1.5 首次登录强制改密门禁
    if user.get("must_change_password") and endpoint not in ("/me", "/auth/password", "/auth/logout"):
        if body_reader is not None:
            handler.close_connection = True
        return _send_json(handler, 403, {"error": "首次登录请先修改初始密码", "must_change_password": True})

    # 2. 写接口严格同源校验
    origin_err = check_write_origin(handler, http_mod, method)
    if origin_err:
        if body_reader is not None:
            handler.close_connection = True
        if maintenance or endpoint == "/auth/password":
            write_admin_audit(user["name"], endpoint, endpoint, False, detail=origin_err, fail_closed=False)
        return _send_json(handler, 403, {"error": origin_err})

    if body_reader is not None:
        body, ok = body_reader()
        if not ok:
            return

    if endpoint == "/auth/password":
        if method != "POST":
            return _send_json(handler, 405, {"error": "仅支持 POST"}, {"Allow": "POST"})
        if user.get("auth_mode") != "session":
            return _send_json(handler, 403, {"error": "仅支持系统管理员会话修改登录密码"})
        data, parse_err = _parse_json_object(body)
        if parse_err:
            return _send_json(handler, 400, {"error": parse_err})
        current_password = data.get("current_password")
        new_password = data.get("new_password")
        if not isinstance(current_password, str) or not isinstance(new_password, str) or not current_password or not new_password:
            return _send_json(handler, 400, {"error": "请输入当前密码和新密码"})
        ok_change, change_err = admin_users.change_password(
            user["username"],
            current_password,
            new_password,
            keep_session_sha256=user.get("session_sha256"),
            http_mod=http_mod,
        )
        if not ok_change:
            write_admin_audit(user["name"], "auth.change_password", user["name"], False, detail=change_err, fail_closed=False)
            return _send_json(handler, 400, {"error": change_err})
        write_admin_audit(user["name"], "auth.change_password", user["name"], True, detail="已吊销其他设备会话", fail_closed=False)
        return _send_json(handler, 200, {"ok": True, "must_change_password": False})

    if maintenance:
        status, payload = admin_maintenance.dispatch(http_mod, user, bearer, method, endpoint, body)
        if status == 200 and payload.get("token"):
            base_url = resolve_mcp_base_url(handler, http_mod, server_port=server_port)
            base_key, _ = normalize_origin(base_url)
            if not base_key or is_non_public_host(base_key[1]):
                origin_key, origin_text = normalize_origin(handler.headers.get("Origin"))
                if origin_key and not is_non_public_host(origin_key[1]):
                    base_url = origin_text
            payload["clients"] = admin_maintenance.client_configs(base_url + http_mod.PATH)
        return _send_json(handler, status, payload)

    if method == "GET" and path == "/api/admin/me":
        return _send_json(handler, 200, _build_me_payload(handler, http_mod, user, server_port=server_port))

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
