#!/usr/bin/env python3
"""ELK 日志查询 MCP 服务的 HTTP 传输（MCP Streamable HTTP，无状态、只返回 JSON，仅标准库，只读）。

与 mcp_server.py（stdio）共用同一套工具实现，供团队通过网络共用一个部署：
  python3 mcp_http.py [--env-file .env]    启动服务（配置见下方环境变量，也可写在 .env 中）
  python3 mcp_http.py gen-token <name>     生成一个成员 token，输出应写入 tokens 文件的条目

环境变量：
  ELK_HTTP_ENV_FILE        等同 --env-file
  ELK_HTTP_HOST            监听地址，默认 127.0.0.1（容器内用 0.0.0.0）
  ELK_HTTP_PORT            端口，默认 8765
  ELK_HTTP_PATH            MCP 端点路径，默认 /mcp
  ELK_HTTP_TOKENS_FILE     成员 token 文件（JSON，见 deploy/tokens.example.json），修改后自动重新加载
  ELK_HTTP_TOKENS          成员 token（JSON，与文件内容相同，或直接写 tokens 数组），适合容器用环境变量配置；
                           与 ELK_HTTP_TOKENS_FILE 可同时使用（合并），文件不存在时只用它；修改后需重启生效
  ELK_HTTP_NO_AUTH         =1 时不校验 token（仅限前面已有反向代理做鉴权的场景）
  ELK_HTTP_DISABLED_TOOLS  全局禁用的工具，逗号分隔，如 code_prepare
  ELK_HTTP_ALLOWED_ORIGINS 允许的 Origin（逗号分隔）；带 Origin 头且不在列表中的请求拒绝（防 DNS rebinding）
  ELK_HTTP_CERT / ELK_HTTP_KEY  证书与私钥路径，配置后直接提供 HTTPS
  ELK_HTTP_MAX_BODY        请求体上限字节数，默认 1048576
  ELK_GITNEXUS_MCP         =1 时托管一个 gitnexus MCP（仅监听本机），并在 /gitnexus/mcp 以成员 token 转发，
                           让远程成员直接查询服务端的 GitNexus 索引（调用链/影响面）
  ELK_GITNEXUS_PORT        托管的 gitnexus MCP 本机端口，默认 8767
  GitLab 仓库定时同步的配置见 repo_sync.py（ELK_GITLAB_URL / ELK_GITLAB_TOKEN 等），配置后自动启用

token 权限：prod=false（默认）的成员查询生产日志会被拒绝，code_* 退化为按分支最新提交（不查生产日志）；
admin=false（默认）的成员调用 elk_doctor 时 fix 会被剥离，只能诊断不能修复，也不能手动触发仓库同步；
code=false 的成员不能使用 code_* 与 /gitnexus/mcp（不能查看源码）。
"""
import argparse
import getpass
import hashlib
import hmac
import http.client
import json
import os
import secrets
import socket
import ssl
import subprocess
import sys
import threading
import time
from datetime import datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import envfile  # noqa: E402

envfile.apply_from_argv()  # 必须在导入 elk_core 之前：其 CONFIG_PATH 在导入时读取 ELK_CONFIG
import unified_config  # noqa: E402
import mcp_server as mcp  # noqa: E402
import admin_api  # noqa: E402
import admin_users  # noqa: E402

_HTTP_SETTINGS = unified_config.get_http_settings() if unified_config.is_enabled() else {}
HOST = _HTTP_SETTINGS.get("host") or os.environ.get("ELK_HTTP_HOST", "127.0.0.1")
PORT = int(_HTTP_SETTINGS.get("port") or os.environ.get("ELK_HTTP_PORT") or 8765)
PATH = _HTTP_SETTINGS.get("path") or ("/" + os.environ.get("ELK_HTTP_PATH", "/mcp").strip("/"))
TOKENS_FILE = os.environ.get("ELK_HTTP_TOKENS_FILE") or (unified_config.config_path() or "")
TOKENS_ENV = os.environ.get("ELK_HTTP_TOKENS", "").strip()
NO_AUTH = bool(_HTTP_SETTINGS["no_auth"]) if "no_auth" in _HTTP_SETTINGS else (os.environ.get("ELK_HTTP_NO_AUTH", "").lower() in ("1", "true", "yes"))
ADMIN_UI = bool(_HTTP_SETTINGS["admin_ui"]) if "admin_ui" in _HTTP_SETTINGS else (os.environ.get("ELK_HTTP_ADMIN_UI", "1").lower() in ("1", "true", "yes"))
DISABLED = set(_HTTP_SETTINGS["disabled_tools"]) if "disabled_tools" in _HTTP_SETTINGS else {t.strip() for t in os.environ.get("ELK_HTTP_DISABLED_TOOLS", "").split(",") if t.strip()}
ORIGINS = set(_HTTP_SETTINGS["allowed_origins"]) if "allowed_origins" in _HTTP_SETTINGS else {o.strip().rstrip("/") for o in os.environ.get("ELK_HTTP_ALLOWED_ORIGINS", "").split(",") if o.strip()}
MAX_BODY = int(_HTTP_SETTINGS.get("max_body") or os.environ.get("ELK_HTTP_MAX_BODY") or 1048576)
GITNEXUS = bool(_HTTP_SETTINGS["gitnexus_mcp"]) if "gitnexus_mcp" in _HTTP_SETTINGS else (os.environ.get("ELK_GITNEXUS_MCP", "").lower() in ("1", "true", "yes"))
GN_PORT = int(_HTTP_SETTINGS.get("gitnexus_port") or os.environ.get("ELK_GITNEXUS_PORT") or 8767)
GN_PREFIX = "/gitnexus"
GN_TOKEN = secrets.token_urlsafe(32)  # 仅本进程与托管的 gitnexus 之间使用，每次启动随机生成
# 会改写服务端 worktree / 索引分组的 gitnexus 工具：共享服务上只读，一律拒绝
GN_BLOCKED = {"rename", "group_sync"}
STARTED_AT = time.time()
GN_STATE = {"pid": None, "restarts": 0, "started_at": None, "error": None}


def sha256(token):
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def token_items(data):
    """{"tokens":[{"name":"alice","sha256":"...","prod":false,"admin":false}]} 或直接是 tokens 数组。
    也接受明文 "token" 字段（不推荐）；disabled=true 的跳过。"""
    items = []
    for t in (data.get("tokens", []) if isinstance(data, dict) else data):
        digest = t.get("sha256") or (sha256(t["token"]) if t.get("token") else None)
        if not t.get("name") or not digest or t.get("disabled"):
            continue
        items.append({"name": t["name"], "sha256": digest.lower(),
                      "prod": t.get("prod") is True, "admin": t.get("admin") is True,
                      "code": t.get("code") is not False})
    return items


class Tokens:
    """成员 token：tokens 文件按 (mtime_ns, size, ino) 自动重新加载，增删成员无需重启；ELK_HTTP_TOKENS 中的条目（static）
    启动时读取一次，与文件合并。只配置环境变量时，镜像默认的 tokens 文件路径不存在也可以正常使用。"""

    def __init__(self, path, static=None, legacy=None):
        self.path, self.static, self.legacy = path, static, legacy
        self.mtime, self._stat_key = None, None
        self.items, self.lock = [], threading.Lock()

    def _load(self):
        paths = []
        stamps = []
        ucfg = unified_config.config_path()
        for path in (self.legacy, self.path):
            if not path:
                continue
            try:
                st = os.stat(path)
            except FileNotFoundError:
                is_unified = bool(ucfg and os.path.abspath(path) == ucfg)
                if path == self.path and self.static is None and not paths and not is_unified:
                    raise
                continue
            paths.append(path)
            stamps.append((path, st.st_mtime_ns, st.st_size, st.st_ino))
        if tuple(stamps) == self._stat_key:
            return
        items = list(self.static or [])
        for path in paths:
            with open(path, encoding="utf-8") as f:
                items.extend(token_items(json.load(f)))
        self.items, self._stat_key = items, tuple(stamps)
        self.mtime = st.st_mtime if paths else "env"
        log("已加载 %d 个成员 token" % len(items))

    def lookup(self, token):
        with self.lock:
            try:
                self._load()
            except (OSError, ValueError, KeyError) as e:  # 文件临时损坏时沿用上一次的有效内容
                log("tokens 文件读取失败，沿用旧内容：%s" % e)
            items = self.items
        digest = sha256(token)
        for t in items:
            if hmac.compare_digest(t["sha256"], digest):
                return t
        return None


TOKENS = Tokens(TOKENS_FILE, legacy="/config/tokens.json" if TOKENS_FILE == "/data/tokens.json" else None) if TOKENS_FILE or TOKENS_ENV else None
ANONYMOUS = {"name": "anonymous", "prod": True, "admin": True, "code": True}


def log(msg):
    safe = str(msg).replace("\r", "\\r").replace("\n", "\\n")
    sys.stderr.write("[%s] %s\n" % (datetime.now().strftime("%Y-%m-%d %H:%M:%S"), safe))
    sys.stderr.flush()


def restrict(req, user):
    """按成员权限改写请求：剥离无权使用的参数，禁用工具直接拒绝。返回 (改写后的请求, 拒绝响应或 None)。"""
    if req.get("method") != "tools/call":
        return req, None
    params = dict(req.get("params") or {})
    name, args = params.get("name"), dict(params.get("arguments") or {})
    def deny(text):
        log("%s 被拒绝 %s：%s" % (user["name"], name, text[:40]))
        return req, mcp.reply(req.get("id"), {"content": [{"type": "text", "text": text}], "isError": True})
    if name in DISABLED:
        return deny("工具 %s 已在服务端禁用" % name)
    if name.startswith("code_") and not user["code"]:
        return deny("当前成员（%s）的 token 没有源码查看权限，请联系 elk MCP 管理员，不要重试。" % user["name"])
    if name == "code_prepare" and (args.get("git_url") or args.get("access_token")) and not user["admin"]:
        return deny("手动 clone GitLab 仓库会写入服务端代码目录，仅管理员 token 可以执行。")
    if name == "code_repos" and args.get("sync") is True and not user["admin"]:
        return deny("只有管理员可以手动触发仓库同步；服务会按计划自动同步，可稍后再查看 code_repos。")
    if not user["prod"] and args.pop("confirm_production", None) is True and name.startswith("elk_") \
            and name != "elk_doctor":
        return deny("当前成员（%s）的 token 没有生产环境权限，无法查询生产日志。请告知用户联系 elk MCP 管理员"
                    "在 tokens 文件中为其开启 prod，不要重试。" % user["name"])
    # code_* 去掉 confirm_production 后按分支最新提交处理，elk_doctor 则跳过生产连通性检查
    if name == "elk_doctor" and not user["admin"]:
        args.pop("fix", None)
    params["arguments"] = args
    return dict(req, params=params), None


def process(req, user):
    if (not isinstance(req, dict) or req.get("jsonrpc") != "2.0"
            or not isinstance(req.get("method"), str)
            or not req.get("method")
            or ("id" in req and (isinstance(req["id"], (bool, list, dict))))):
        return mcp.reply(None, error={"code": -32600, "message": "Invalid Request"})
    params = req.get("params", {})
    invalid_params = not isinstance(params, dict)
    if not invalid_params and req["method"] == "tools/call":
        invalid_params = (not isinstance(params.get("name"), str)
                          or not params.get("name")
                          or not isinstance(params.get("arguments", {}), dict))
    if invalid_params:
        return (mcp.reply(req["id"], error={"code": -32602, "message": "Invalid params"})
                if req.get("id") is not None else None)
    start = time.time()
    who = user.get("name") if user and user.get("name") != "anonymous" else ""
    req, denied = restrict(req, user)
    if denied:
        if req.get("method") == "tools/call" and who:
            p = req.get("params") or {}
            content = ((denied.get("result") or {}).get("content") or [{}])[0]
            mcp.diag.log_call(p.get("name"), p.get("arguments") or {}, False,
                              int((time.time() - start) * 1000), err=content.get("text") or "权限被拒绝",
                              user=who, include_refs=False)
        return denied
    mcp.diag.set_call_user(who)
    try:
        msg = mcp.handle(req)
    finally:
        mcp.diag.set_call_user(None)
    if req.get("method") == "tools/call" and msg is not None:
        p = req.get("params") or {}
        err = (msg.get("result") or {}).get("isError")
        log("%s %s env=%s %s %dms" % (user["name"], p.get("name"), (p.get("arguments") or {}).get("env") or "-",
                                      "ERR" if err else "ok", (time.time() - start) * 1000))
    elif req.get("method") == "tools/list" and msg and DISABLED:
        msg["result"] = {"tools": [t for t in msg["result"]["tools"] if t["name"] not in DISABLED]}
    return msg


class ProxyAuditResult:
    """Observe the response without changing the bytes forwarded to the client."""
    limit = 4 * 1024 * 1024

    def __init__(self, request_id, content_type):
        self.request_id = request_id
        self.sse = content_type.split(";")[0].strip().lower() == "text/event-stream"
        self.buffer = bytearray()
        self.event = []
        self.event_size = 0
        self.skip = False
        self.partial_line = False
        self.ok = None

    def observe_message(self, raw):
        try:
            msg = json.loads(raw)
        except (ValueError, UnicodeError, RecursionError):
            return
        if not isinstance(msg, dict) or "id" not in msg or msg["id"] != self.request_id:
            return
        if "error" in msg:
            self.ok = False
        elif isinstance(msg.get("result"), dict):
            self.ok = msg["result"].get("isError") is not True

    def feed(self, chunk):
        if self.ok is not None:
            return
        if not self.sse:
            if len(self.buffer) + len(chunk) <= self.limit and not self.skip:
                self.buffer.extend(chunk)
            else:
                self.skip = True
            return
        parts = chunk.split(b"\n")
        for i, part in enumerate(parts):
            if len(self.buffer) + len(part) > self.limit:
                self.skip = self.partial_line = True
            if not self.partial_line:
                self.buffer.extend(part)
            if i < len(parts) - 1:
                if not self.partial_line:
                    self.line(bytes(self.buffer).rstrip(b"\r"))
                self.buffer.clear()
                self.partial_line = False

    def line(self, raw):
        if not raw:
            if self.event and not self.skip:
                self.observe_message(b"\n".join(self.event))
            self.event.clear()
            self.event_size = 0
            self.skip = False
        elif raw == b"data" or raw.startswith(b"data:"):
            data = raw[5:]
            if data.startswith(b" "):
                data = data[1:]
            self.event_size += len(data) + 1
            if self.event_size > self.limit:
                self.skip = True
            if not self.skip:
                self.event.append(data)

    def finish(self):
        if not self.sse and not self.skip:
            self.observe_message(self.buffer)


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    server_version = "elk-mcp"
    timeout = 30

    def log_message(self, fmt, *args):  # 访问日志由 process 按工具调用输出，这里静默
        pass

    def _send(self, code, body=None, ctype="application/json", headers=None):
        data = b"" if body is None else (body if isinstance(body, bytes) else
                                         json.dumps(body, ensure_ascii=False).encode("utf-8"))
        self.send_response(code)
        hdrs = headers or {}
        for k, v in hdrs.items():
            self.send_header(k, v)
        if self.close_connection and not any(k.lower() == "connection" for k in hdrs):
            self.send_header("Connection", "close")
        if data:
            self.send_header("Content-Type", ctype + "; charset=utf-8")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        if data:
            self.wfile.write(data)

    def _error(self, code, message, headers=None):
        self._send(code, {"jsonrpc": "2.0", "id": None, "error": {"code": -32000, "message": message}},
                   headers=headers)

    def _client(self):
        return admin_api.client_ip(self)

    def _auth(self, close_on_err=False):
        """返回成员信息；失败时已发送 401 并返回 None。"""
        if NO_AUTH:
            return ANONYMOUS
        auth = self.headers.get("Authorization", "")
        token = auth[7:].strip() if auth[:7].lower() == "bearer " else ""
        user = TOKENS.lookup(token) if token else None
        if not user:
            if close_on_err:
                self.close_connection = True
            log("鉴权失败 from %s" % self._client())
            self._error(401, "未授权：请在 Authorization 头中携带 Bearer token",
                        {"WWW-Authenticate": 'Bearer realm="elk-mcp"'})
        return user

    def _origin_ok(self, close_on_err=False):
        origin = self.headers.get("Origin")
        if not origin or origin.rstrip("/") in ORIGINS:
            return True
        if close_on_err:
            self.close_connection = True
        self._error(403, "Origin 不被允许: %s" % origin)
        return False

    def _is_gitnexus(self):
        return GITNEXUS and (self.path == GN_PREFIX or self.path.startswith(GN_PREFIX + "/"))

    def _is_admin_ui(self):
        p = self.path.split("?", 1)[0]
        return ADMIN_UI and (p == "/admin" or p.startswith("/admin/"))

    def _is_admin_api(self):
        p = self.path.split("?", 1)[0]
        return ADMIN_UI and (p == "/api/admin" or p.startswith("/api/admin/"))

    def _parse_body_length(self):
        """仅检查帧头（不阻塞读体）：拒绝 Transfer-Encoding、重复/非法 Content-Length 与超限请求体。返回 (length, ok)。"""
        if self.headers.get("Transfer-Encoding"):
            self.close_connection = True
            self._error(400, "Transfer-Encoding 不受支持，请发送 Content-Length")
            return None, False
        cl_values = self.headers.get_all("Content-Length") or []
        if len(cl_values) > 1:
            self.close_connection = True
            self._error(400, "重复的 Content-Length 头")
            return None, False
        try:
            length = int(cl_values[0]) if cl_values else 0
            if length < 0:
                raise ValueError()
        except ValueError:
            self.close_connection = True
            self._error(400, "Content-Length 无效")
            return None, False
        if length > MAX_BODY:
            self.close_connection = True
            self._error(413, "请求体过大")
            return None, False
        return length, True

    def _read_body_bytes(self, length):
        """按已校验的 Content-Length 读取请求体，超时或不完整时断开连接并返回 (None, False)。"""
        if length <= 0:
            return b"", True
        try:
            data = self.rfile.read(length)
        except (socket.timeout, TimeoutError):
            self.close_connection = True
            try:
                self._error(408, "请求体读取超时")
            except OSError:
                pass
            return None, False
        if len(data) < length:
            self.close_connection = True
            try:
                self._error(400, "请求体不完整")
            except OSError:
                pass
            return None, False
        return data, True

    def _read_body(self):
        """校验帧头并读取请求体。返回 (body, ok)。"""
        length, ok = self._parse_body_length()
        if not ok:
            return None, False
        return self._read_body_bytes(length)

    def _proxy_gitnexus(self, body=b"", body_reader=None):
        """以成员 token 鉴权后，把请求转发给本机托管的 gitnexus MCP（换成内部 token）；SSE/分块响应边读边转发。"""
        has_unread = body_reader is not None
        if not self._origin_ok(close_on_err=has_unread):
            return
        user = self._auth(close_on_err=has_unread)
        if not user:
            return
        who = user.get("name") if user.get("name") != "anonymous" else ""
        if not user["code"]:
            if has_unread:
                self.close_connection = True
            if who:
                mcp.diag.log_call("gitnexus:proxy", {}, False, 0,
                                  err="当前成员没有源码查看权限", user=who, include_refs=False)
            return self._error(403, "当前成员没有源码查看权限")
        if body_reader is not None:
            body, ok = body_reader()
            if not ok:
                return
        gn_tool, gn_args, start = None, {}, time.time()
        req = None
        if body:
            try:
                req = json.loads(body.decode("utf-8"))
            except (ValueError, UnicodeDecodeError):
                req = None
            if isinstance(req, list):
                return self._send(400, mcp.reply(None, error={"code": -32600, "message": "GitNexus 代理不支持 JSON-RPC 批量请求"}))
            if isinstance(req, dict) and req.get("method") == "tools/call":
                raw_params = req.get("params")
                if raw_params is not None and not isinstance(raw_params, dict):
                    return self._send(400, mcp.reply(req.get("id"), error={"code": -32602, "message": "Invalid params"}))
                params = raw_params or {}
                gn_tool = params.get("name")
                if not isinstance(gn_tool, str) or not gn_tool:
                    return self._send(400, mcp.reply(req.get("id"), error={"code": -32602, "message": "Invalid params"}))
                gn_args = params.get("arguments") if isinstance(params.get("arguments"), dict) else {}
                log("%s gitnexus:%s" % (user["name"], gn_tool))
                if gn_tool in GN_BLOCKED:
                    deny_text = ("团队共享的 GitNexus 为只读，不支持 %s。需要重构时请在自己本机的仓库中操作。" % gn_tool)
                    if who:
                        mcp.diag.log_call("gitnexus:" + str(gn_tool), gn_args, False,
                                          int((time.time() - start) * 1000), err=deny_text,
                                          user=who, include_refs=False)
                    return self._send(200, mcp.reply(req.get("id"), {"content": [{"type": "text", "text": deny_text}],
                        "isError": True}))
        headers = {k: self.headers[k] for k in ("Content-Type", "Accept", "Mcp-Session-Id",
                                                 "Mcp-Protocol-Version", "Last-Event-ID") if self.headers.get(k)}
        headers["Authorization"] = "Bearer " + GN_TOKEN
        # GET 是服务端推送的长连接，不设读超时
        conn = http.client.HTTPConnection("127.0.0.1", GN_PORT, timeout=None if self.command == "GET" else 600)
        try:
            conn.request(self.command, self.path[len(GN_PREFIX):] or "/", body=body or None, headers=headers)
            resp = conn.getresponse()
        except OSError as e:
            conn.close()
            if gn_tool and who:
                mcp.diag.log_call("gitnexus:" + str(gn_tool), gn_args, False,
                                  int((time.time() - start) * 1000), err="GitNexus 服务暂不可用: %s" % e,
                                  user=who, include_refs=False)
            return self._error(502, "GitNexus 服务暂不可用（%s），请稍后重试或联系管理员" % e)
        audit = ProxyAuditResult(req.get("id"), resp.getheader("Content-Type") or "") if gn_tool and who else None
        complete = False
        self.send_response(resp.status)
        for k in ("Content-Type", "Mcp-Session-Id", "Mcp-Protocol-Version", "Cache-Control", "Allow"):
            if resp.getheader(k):
                self.send_header(k, resp.getheader(k))
        try:
            if resp.getheader("Content-Length") is not None:
                data = resp.read()
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)
                if audit:
                    if audit.sse:
                        audit.feed(data)
                    else:
                        audit.observe_message(data)
            else:
                self.send_header("Transfer-Encoding", "chunked")
                self.end_headers()
                while True:
                    chunk = resp.read1(65536)
                    if not chunk:
                        break
                    self.wfile.write(b"%x\r\n%s\r\n" % (len(chunk), chunk))
                    self.wfile.flush()
                    if audit:
                        audit.feed(chunk)
                self.wfile.write(b"0\r\n\r\n")
                self.close_connection = True
            complete = True
        except (OSError, http.client.HTTPException):
            self.close_connection = True
        finally:
            conn.close()
            if gn_tool and who:
                audit.finish()
                ok = complete and 200 <= resp.status < 300 and audit.ok is True
                if not 200 <= resp.status < 300:
                    error = "GitNexus HTTP %d" % resp.status
                elif complete and audit.ok is False:
                    error = "GitNexus 工具返回错误"
                else:
                    error = "GitNexus 调用结果未知：未收到完整终态响应"
                mcp.diag.log_call("gitnexus:" + str(gn_tool), gn_args, ok,
                                  int((time.time() - start) * 1000),
                                  err=None if ok else error,
                                  user=who, include_refs=False)

    def do_GET(self):
        if self.path.split("?")[0] == "/healthz":
            return self._send(200, b"ok", "text/plain")
        if self._is_admin_ui():
            return admin_api.serve_static(self, self.path)
        if self._is_admin_api():
            return admin_api.handle_api(self, sys.modules[__name__], "GET", self.path)
        if self._is_gitnexus():
            return self._proxy_gitnexus()
        if self.path.split("?")[0] == PATH:  # 不提供服务端推送的 SSE 流
            return self._send(405, headers={"Allow": "POST"})
        self._send(404)

    def do_DELETE(self):
        if self._is_admin_api():
            length, ok = self._parse_body_length()
            if not ok:
                return
            reader = (lambda: self._read_body_bytes(length)) if length > 0 else None
            return admin_api.handle_api(self, sys.modules[__name__], "DELETE", self.path, body_reader=reader)
        if self._is_gitnexus():
            length, ok = self._parse_body_length()
            if not ok:
                return
            reader = (lambda: self._read_body_bytes(length)) if length > 0 else None
            return self._proxy_gitnexus(body_reader=reader)
        if self.headers.get("Transfer-Encoding") or self.headers.get("Content-Length"):
            self.close_connection = True
        self._send(405, headers={"Allow": "POST"})  # elk MCP 无状态，没有会话可结束

    def do_PATCH(self):
        if not self._is_admin_api():
            if self.headers.get("Transfer-Encoding") or self.headers.get("Content-Length"):
                self.close_connection = True
            return self._send(405, headers={"Allow": "POST"})
        length, ok = self._parse_body_length()
        if not ok:
            return
        reader = (lambda: self._read_body_bytes(length)) if length > 0 else None
        return admin_api.handle_api(self, sys.modules[__name__], "PATCH", self.path, body_reader=reader)

    def do_POST(self):
        if self._is_admin_api():
            length, ok = self._parse_body_length()
            if not ok:
                return
            reader = (lambda: self._read_body_bytes(length)) if length > 0 else None
            return admin_api.handle_api(self, sys.modules[__name__], "POST", self.path, body_reader=reader)
        if self._is_gitnexus():
            length, ok = self._parse_body_length()
            if not ok:
                return
            reader = (lambda: self._read_body_bytes(length)) if length > 0 else None
            return self._proxy_gitnexus(body_reader=reader)
        if self.path.split("?")[0] != PATH:
            if self.headers.get("Transfer-Encoding") or self.headers.get("Content-Length"):
                self.close_connection = True
            return self._send(404)
        length, ok = self._parse_body_length()
        if not ok:
            return
        if not self._origin_ok(close_on_err=length > 0):
            return
        user = self._auth(close_on_err=length > 0)
        if not user:
            return
        body, ok = self._read_body_bytes(length)
        if not ok:
            return
        if not body:
            return self._error(400, "请求体为空")
        try:
            req = json.loads(body.decode("utf-8"))
        except (ValueError, UnicodeDecodeError):
            return self._send(400, mcp.reply(None, error={"code": -32700, "message": "Parse error"}))
        if isinstance(req, list):
            if not req:
                return self._send(400, mcp.reply(None, error={"code": -32600, "message": "Invalid Request"}))
            out = [m for m in (process(r, user) for r in req) if m is not None]
            return self._send(200, out) if out else self._send(202)
        msg = process(req, user)
        self._send(200, msg) if msg is not None else self._send(202)


class HTTPServer(ThreadingHTTPServer):
    """扩大监听队列（默认 5），避免并发突发连接被内核 RST。"""
    daemon_threads = True
    request_queue_size = 64


def start_gitnexus():
    """托管 gitnexus MCP（只监听 127.0.0.1，内部 token 经环境变量传入，不出现在命令行）；退出后自动重启。"""
    ccfg = mcp.code.load_code_config()
    gn = mcp.code.gitnexus(ccfg)
    if gn.get("error"):
        GN_STATE["error"] = gn["error"]
        log("%s；/gitnexus/mcp 不可用" % gn["error"])
        return
    log("使用 %s" % mcp.code.gitnexus_bin.describe(gn))
    logfile = os.path.join(mcp.code._cache_dir(ccfg), "gitnexus-mcp.log")
    env = dict(mcp.code._gitnexus_env(ccfg), GITNEXUS_MCP_AUTH_TOKEN=GN_TOKEN)

    def loop():
        first = True
        while True:
            with open(logfile, "a", encoding="utf-8") as out:
                proc = subprocess.Popen(gn["argv"] + ["mcp", "--http", "--host", "127.0.0.1", "--port", str(GN_PORT)],
                                        env=env, stdout=out, stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL)
                GN_STATE.update(pid=proc.pid, started_at=datetime.now().strftime("%Y-%m-%d %H:%M:%S"), error=None)
                if not first:
                    GN_STATE["restarts"] = GN_STATE.get("restarts", 0) + 1
                first = False
                log("gitnexus MCP 已启动（pid %d，127.0.0.1:%d，转发路径 %s/mcp）" % (proc.pid, GN_PORT, GN_PREFIX))
                code = proc.wait()
            GN_STATE.update(pid=None, error="退出码 %s" % code)
            log("gitnexus MCP 退出（%s），5 秒后重启，详见 %s" % (code, logfile))
            time.sleep(5)

    threading.Thread(target=loop, name="gitnexus-mcp", daemon=True).start()


def gen_token(name):
    token = "elk_" + secrets.token_urlsafe(32)
    print("成员 %s 的 token（只显示这一次，请通过私密渠道发给对方）：\n\n  %s\n" % (name, token))
    print("把下面这行加入 tokens 文件的 tokens 数组，或环境变量 ELK_HTTP_TOKENS 的数组（需要查生产时把 prod 改为 true）：\n")
    print("  " + json.dumps({"name": name, "sha256": sha256(token), "prod": False, "admin": False}))


def _cli_admin_user(argv):
    parser = argparse.ArgumentParser(prog="mcp_http.py admin-user", description="管理控制台系统管理员账号维护")
    sub = parser.add_subparsers(dest="action")

    for cmd_name in ("set-password", "reset-password"):
        p = sub.add_parser(cmd_name, help="创建或重置管理员登录密码")
        p.add_argument("username", help="管理员用户名（如 admin）")
        grp = p.add_mutually_exclusive_group()
        grp.add_argument("--password", help="显式指定新密码（至少 10 位且包含字母和数字）")
        grp.add_argument("--generate", action="store_true", help="生成 16 位随机初始密码并在终端显示一次")
        p.add_argument("--must-change", action="store_true", help="要求首次登录后强制修改密码")
        p.add_argument("--no-prod", action="store_true", help="不授予生产环境查询权限")
        p.add_argument("--no-code", action="store_true", help="不授予源码查看权限")

    sub.add_parser("list", help="列出当前已配置的管理员账号")

    hp = sub.add_parser("hash-password", help="生成密码哈希（用于写入 config.json 的 admin_users.password_hash）")
    hp.add_argument("--password", help="显式指定密码（至少 10 位且包含字母和数字）")

    args = parser.parse_args(argv)
    mod = sys.modules[__name__]
    if args.action == "hash-password":
        if args.password is not None:
            pwd = args.password
        else:
            if not sys.stdin.isatty():
                sys.exit("非交互终端请指定 --password <密码>")
            pwd = getpass.getpass("请输入管理员密码（至少 10 位，包含字母和数字）: ")
            confirm = getpass.getpass("请再次输入密码: ")
            if pwd != confirm:
                sys.exit("两次输入的密码不一致")
        policy_err = admin_users.validate_password_policy(pwd)
        if policy_err:
            sys.exit("密码不符合强度要求: %s" % policy_err)
        print(admin_users.hash_password(pwd))
        return
    if args.action == "list":
        try:
            users = admin_users.list_users(http_mod=mod)
        except (ValueError, OSError) as exc:
            sys.exit("读取管理员账号失败: %s" % exc)
        path = admin_users.users_file_path(http_mod=mod)
        if not users:
            print("尚未配置管理员账号（存储路径: %s）" % path)
            return
        print("管理员账号（%s）：" % path)
        for u in users:
            print("  - %s (prod=%s, code=%s, disabled=%s, must_change_password=%s, updated_at=%s)" % (
                u["username"], u["prod"], u["code"], u["disabled"],
                u["must_change_password"], u["updated_at"] or "-",
            ))
        return

    if args.action in ("set-password", "reset-password"):
        err = admin_users.validate_username(args.username)
        if err:
            sys.exit("用户名无效: %s" % err)
        generated = False
        if args.generate:
            password = admin_users.generate_initial_password(16)
            generated = True
        elif args.password is not None:
            password = args.password
            policy_err = admin_users.validate_password_policy(password)
            if policy_err:
                sys.exit("密码不符合强度要求: %s" % policy_err)
        else:
            if not sys.stdin.isatty():
                sys.exit("非交互终端请指定 --password <密码> 或 --generate")
            password = getpass.getpass("请输入新密码（至少 10 位，包含字母和数字）: ")
            confirm = getpass.getpass("请再次输入新密码: ")
            if password != confirm:
                sys.exit("两次输入的密码不一致")
            policy_err = admin_users.validate_password_policy(password)
            if policy_err:
                sys.exit("密码不符合强度要求: %s" % policy_err)
        try:
            rec = admin_users.set_user_password(
                args.username,
                password=password,
                prod=False if args.no_prod else None,
                code=False if args.no_code else None,
                must_change_password=bool(args.must_change),
                http_mod=mod,
            )
        except (ValueError, OSError) as exc:
            sys.exit("保存管理员密码失败: %s" % exc)
        path = admin_users.users_file_path(http_mod=mod)
        print("管理员账号已更新: %s (prod=%s, code=%s, must_change_password=%s)" % (
            rec["username"], rec["prod"], rec["code"], rec["must_change_password"],
        ))
        if generated:
            print("初始密码（只显示这一次，请妥善保存）：\n")
            print("  %s\n" % password)
        print("已写入: %s（已吊销该账号既有会话）" % path)
        return

    parser.print_help()
    sys.exit(2)


def main():
    if len(sys.argv) >= 2 and sys.argv[1] == "gen-token":
        if len(sys.argv) != 3:
            sys.exit("用法: mcp_http.py gen-token <成员名>")
        return gen_token(sys.argv[2])
    if len(sys.argv) >= 2 and sys.argv[1] == "admin-user":
        return _cli_admin_user(sys.argv[2:])
    if unified_config.is_enabled():
        try:
            if unified_config.ensure_migrated():
                log("已从旧配置迁移并生成统一配置文件: %s" % unified_config.config_path())
        except (ValueError, OSError) as exc:
            sys.exit("读取或迁移统一配置文件失败: %s" % exc)
    if ADMIN_UI:
        try:
            bootstrapped = admin_users.ensure_bootstrap(sys.modules[__name__])
        except (ValueError, OSError) as exc:
            sys.exit("初始化管理控制台管理员账号失败: %s" % exc)
        if bootstrapped:
            log("已初始化管理控制台管理员账号: %s" % bootstrapped)
        setup_tok = admin_users.ensure_setup_token(sys.modules[__name__])
        if setup_tok:
            log("首次使用管理控制台初始化令牌（一次性有效，初始化后自动作废）：%s" % setup_tok)
    if not NO_AUTH and not TOKENS:
        sys.exit("未配置 ELK_CONFIG_FILE、ELK_HTTP_TOKENS 或 ELK_HTTP_TOKENS_FILE。团队共享必须启用 token 鉴权；"
                 "若前面已有反向代理做鉴权，可设置 ELK_HTTP_NO_AUTH=1。")
    if TOKENS and TOKENS_ENV:
        try:
            TOKENS.static = token_items(json.loads(TOKENS_ENV))
        except (ValueError, TypeError, AttributeError, KeyError) as e:
            sys.exit("ELK_HTTP_TOKENS 不是合法的 tokens JSON（数组或 {\"tokens\": [...]}）：%s" % e)
    if TOKENS:
        TOKENS._load()  # 启动时校验并加载一次，文件有误时直接报错退出
        if not TOKENS.items:
            log("警告：当前尚无可用成员 token（请先在管理控制台添加成员）")
    srv = HTTPServer((HOST, PORT), Handler)
    scheme = "http"
    http_cfg = unified_config.get_http_settings() if unified_config.is_enabled() else {}
    cert = http_cfg.get("cert") or os.environ.get("ELK_HTTP_CERT")
    key = http_cfg.get("key") or os.environ.get("ELK_HTTP_KEY")
    if cert:
        ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        ctx.load_cert_chain(cert, key or None)
        srv.socket = ctx.wrap_socket(srv.socket, server_side=True)
        scheme = "https"
    global STARTED_AT
    STARTED_AT = time.time()
    log("elk MCP HTTP 服务已启动: %s://%s:%d%s（鉴权: %s，禁用工具: %s%s）"
        % (scheme, HOST, PORT, PATH, "关闭" if NO_AUTH else "Bearer token",
           ",".join(sorted(DISABLED)) or "无",
           "，管理控制台: /admin" if ADMIN_UI else ""))
    mcp.repo_sync.start_scheduler(None, log)
    ccfg = mcp.code.load_code_config()
    if ccfg["roots"] and ccfg["refresh_interval"] > 0:
        mcp.repo_sync.start_refresher(ccfg, log)
        log("已有分支 worktree 每 %d 秒推进到远程最新并增量更新索引" % ccfg["refresh_interval"])
    if GITNEXUS:
        start_gitnexus()
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        srv.server_close()


if __name__ == "__main__":
    main()
