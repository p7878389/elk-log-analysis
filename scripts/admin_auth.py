"""管理员身份校验、Session Cookie、可信代理、限流和写请求同源策略。"""
import ipaddress
import math
import os
import socket
import ssl
import threading
import time
import urllib.parse

import admin_users
import unified_config


LOOPBACK_HOSTS = {"127.0.0.1", "localhost", "::1"}
SESSION_COOKIE_NAME = "elk_admin_session"


def normalize_origin(raw):
    """把 Origin 字符串规范化为 (scheme, host_lower, effective_port) 与规范文本；非法返回 (None, None)。"""
    if not raw or not isinstance(raw, str):
        return None, None
    s = raw.strip()
    if not s or s.lower() == "null":
        return None, None
    parts = urllib.parse.urlsplit(s)
    if parts.scheme not in ("http", "https") or not parts.hostname:
        return None, None
    if parts.username or parts.password or parts.query or parts.fragment:
        return None, None
    if parts.path not in ("", "/"):
        return None, None
    try:
        port = parts.port or (443 if parts.scheme == "https" else 80)
    except ValueError:
        return None, None
    host = parts.hostname.lower()
    default_port = (parts.scheme == "https" and port == 443) or (parts.scheme == "http" and port == 80)
    host_fmt = "[%s]" % host if ":" in host else host
    text = "%s://%s" % (parts.scheme, host_fmt) if default_port else "%s://%s:%d" % (parts.scheme, host_fmt, port)
    return (parts.scheme, host, port), text


def _collect_origins(scheme, hosts, port):
    keys, texts = set(), []
    for h in hosts:
        key, text = normalize_origin(_format_origin(scheme, h, port))
        if key and key not in keys:
            keys.add(key)
            texts.append(text)
    return keys, texts


def _publish_origin_hosts(pub_raw, env):
    """从 ELK_HTTP_PUBLISH（及可选 ELK_HOST_IP）推导宿主机侧可访问的 Origin 主机列表与端口。"""
    if not pub_raw or not (pub_raw.isdigit() or ":" in pub_raw):
        return None, None
    pub_host, pub_port = _parse_publish(pub_raw, 0)
    if pub_port <= 0 or pub_port > 65535:
        return None, None
    if pub_host in LOOPBACK_HOSTS:
        hosts = ["127.0.0.1", "localhost"] if pub_host in ("127.0.0.1", "localhost") else [pub_host]
        return hosts, pub_port
    if pub_host and pub_host not in ("0.0.0.0", "::"):
        return [pub_host], pub_port
    hosts = ["127.0.0.1", "localhost"]
    if pub_host == "::":
        hosts.append("::1")
    host_ip = (env.get("ELK_HOST_IP") or "").strip()
    if host_ip and not is_non_public_host(host_ip):
        hosts.append(host_ip)
    return hosts, pub_port


def resolve_admin_origins(http_mod, server_port=None, environ=None):
    """解析管理写接口允许的同源基准（绝不参考 Host 或 X-Forwarded-*）。

    优先级：
      1. ELK_HTTP_ADMIN_ORIGIN / config.json http.admin_origin（显式配置，逗号分隔可多个）
      2. ELK_DOMAIN / config.json http.domain（推导 https://<ELK_DOMAIN>）
      3. 仅回环监听（127.0.0.1 / localhost / ::1）时默认使用监听协议 + 回环地址 + 端口
      4. 容器发布配置（ELK_HTTP_PUBLISH + 可选 ELK_HOST_IP）推导宿主机访问 Origin
      5. 非回环监听且未配置上述变量 → 空集合（管理 GET 只读可看，写接口一律 403）
    """
    env = os.environ if environ is None else environ
    ucfg_http = unified_config.get_http_section(environ=env) if unified_config.is_enabled(environ=env) else {}
    explicit = (env.get("ELK_HTTP_ADMIN_ORIGIN") or str(ucfg_http.get("admin_origin") or "")).strip()
    if explicit:
        keys, texts = set(), []
        for item in explicit.split(","):
            key, text = normalize_origin(item)
            if key:
                keys.add(key)
                if text not in texts:
                    texts.append(text)
        return {"keys": keys, "origins": texts, "source": "ELK_HTTP_ADMIN_ORIGIN",
                "write_enabled": bool(keys), "hint": "" if keys else "ELK_HTTP_ADMIN_ORIGIN 格式无效"}
    domain = (env.get("ELK_DOMAIN") or str(ucfg_http.get("domain") or "")).strip()
    if domain:
        cand = domain if "://" in domain else ("https://" + domain)
        key, text = normalize_origin(cand)
        if key:
            return {"keys": {key}, "origins": [text], "source": "ELK_DOMAIN",
                    "write_enabled": True, "hint": ""}
    scheme = "https" if (env.get("ELK_HTTP_CERT") or ucfg_http.get("cert")) else "http"
    host = (getattr(http_mod, "HOST", "") or "").strip().lower()
    if host in LOOPBACK_HOSTS:
        port = int(server_port or getattr(http_mod, "PORT", 8765))
        cands = ["127.0.0.1", "localhost"] if host in ("127.0.0.1", "localhost") else [host]
        keys, texts = _collect_origins(scheme, cands, port)
        return {"keys": keys, "origins": texts, "source": "loopback",
                "write_enabled": True, "hint": ""}
    pub_hosts, pub_port = _publish_origin_hosts((env.get("ELK_HTTP_PUBLISH") or "").strip(), env)
    if pub_hosts:
        keys, texts = _collect_origins(scheme, pub_hosts, pub_port)
        if keys:
            return {"keys": keys, "origins": texts, "source": "publish",
                    "write_enabled": True, "hint": ""}
    return {"keys": set(), "origins": [], "source": "unconfigured", "write_enabled": False,
            "hint": "非回环监听且未配置 admin_origin / ELK_HTTP_ADMIN_ORIGIN（或 ELK_DOMAIN），当前管理控制台仅开放只读查询；"
                    "请在 config.json 的 http.admin_origin（或 .env 的 ELK_HTTP_ADMIN_ORIGIN）中设置公开来源后生效。"}


def _clean_ip(raw):
    if not raw or not isinstance(raw, str):
        return None
    s = raw.strip()
    if s.startswith("[") and "]" in s:
        s = s[1:s.index("]")]
    try:
        addr = ipaddress.ip_address(s)
    except ValueError:
        return None
    if isinstance(addr, ipaddress.IPv6Address) and addr.ipv4_mapped:
        return str(addr.ipv4_mapped)
    return str(addr)


def _trusted_networks(environ=None):
    env = os.environ if environ is None else environ
    raw_env = (env.get("ELK_HTTP_TRUSTED_PROXIES") or "").strip()
    parts = [p.strip() for p in raw_env.split(",") if p.strip()]
    if not parts and unified_config.is_enabled(environ=env):
        tp = unified_config.get_http_section(environ=env).get("trusted_proxies")
        if isinstance(tp, list):
            parts = [str(p).strip() for p in tp if str(p).strip()]
        elif isinstance(tp, str):
            parts = [p.strip() for p in tp.split(",") if p.strip()]
    nets = []
    for part in parts:
        try:
            nets.append(ipaddress.ip_network(part, strict=False))
        except ValueError:
            continue
    return nets


def client_ip(handler, environ=None):
    """提取限流用客户端 IP：直连固定取对端 IP；仅当对端属于 ELK_HTTP_TRUSTED_PROXIES 时读取代理转发头。"""
    peer_raw = handler.client_address[0] if getattr(handler, "client_address", None) else "127.0.0.1"
    peer = _clean_ip(peer_raw) or str(peer_raw)
    nets = _trusted_networks(environ)
    if not nets:
        return peer
    try:
        peer_addr = ipaddress.ip_address(peer)
    except ValueError:
        return peer
    if not any(peer_addr in net for net in nets):
        return peer
    # 仅在可信代理网段内采信转发头：优先从右往左解析 X-Forwarded-For（跳过可信代理跳），
    # 防止透传的伪造 X-Real-IP 或左侧伪造 XFF 绕过限流；仅无 XFF 时回退 X-Real-IP。
    xff = (handler.headers.get("X-Forwarded-For") or "").strip()
    if xff:
        hops = []
        for part in xff.split(","):
            ip = _clean_ip(part)
            if ip:
                hops.append(ip)
        for ip in reversed(hops):
            try:
                if not any(ipaddress.ip_address(ip) in net for net in nets):
                    return ip
            except ValueError:
                continue
        return hops[0] if hops else peer
    real_ip = _clean_ip(handler.headers.get("X-Real-IP") or "")
    if real_ip:
        return real_ip
    return peer


class AuthRateLimiter:
    """按客户端 IP 统计 401 鉴权失败，1 分钟内超限短暂封禁 60 秒。"""

    def __init__(self, max_failures=10, window_sec=60, ban_sec=60, max_entries=10000):
        self.max_failures = max_failures
        self.window_sec = window_sec
        self.ban_sec = ban_sec
        self.max_entries = max(1, int(max_entries))
        self._lock = threading.Lock()
        self._fails = {}
        self._bans = {}
        self._last_prune = 0.0

    def _prune(self, now):
        cutoff = now - self.window_sec
        for k, until in list(self._bans.items()):
            if until <= now:
                del self._bans[k]
        for k, hist in list(self._fails.items()):
            kept = [t for t in hist if t >= cutoff]
            if kept:
                self._fails[k] = kept
            else:
                del self._fails[k]
        if len(self._fails) > self.max_entries:
            overflow = len(self._fails) - self.max_entries
            for k, _ in sorted(self._fails.items(), key=lambda kv: kv[1][-1])[:overflow]:
                del self._fails[k]
        if len(self._bans) > self.max_entries:
            overflow = len(self._bans) - self.max_entries
            for k, _ in sorted(self._bans.items(), key=lambda kv: kv[1])[:overflow]:
                del self._bans[k]
        self._last_prune = now

    def _maybe_prune(self, now):
        if (len(self._fails) + len(self._bans) >= self.max_entries
                or (self._last_prune and now - self._last_prune >= self.window_sec)):
            self._prune(now)
        elif not self._last_prune:
            self._last_prune = now

    def check(self, ip, now=None):
        now = time.monotonic() if now is None else now
        with self._lock:
            self._maybe_prune(now)
            until = self._bans.get(ip, 0)
            if until > now:
                return True, max(1, int(math.ceil(until - now)))
            if ip in self._bans:
                del self._bans[ip]
            return False, 0

    def record_failure(self, ip, now=None):
        now = time.monotonic() if now is None else now
        with self._lock:
            self._maybe_prune(now)
            cutoff = now - self.window_sec
            hist = [t for t in self._fails.get(ip, []) if t >= cutoff]
            hist.append(now)
            if len(hist) >= self.max_failures:
                self._bans[ip] = now + self.ban_sec
                self._fails.pop(ip, None)
                if len(self._bans) > self.max_entries:
                    self._prune(now)
                return True
            self._fails[ip] = hist
            if len(self._fails) > self.max_entries:
                self._prune(now)
            return False

    def reset(self):
        with self._lock:
            self._fails.clear()
            self._bans.clear()
            self._last_prune = 0.0


RATE_LIMITER = AuthRateLimiter()
FORBIDDEN_WRITE_LIMITER = AuthRateLimiter()


def parse_session_cookie(handler, name=SESSION_COOKIE_NAME):
    """从请求 Cookie 头安全提取指定名称的 Cookie 值。"""
    headers = getattr(handler, "headers", None)
    if headers is None:
        return ""
    raw_list = headers.get_all("Cookie") if hasattr(headers, "get_all") else None
    if not raw_list:
        single = headers.get("Cookie", "")
        raw_list = [single] if single else []
    for header_val in raw_list:
        if not header_val:
            continue
        for part in header_val.split(";"):
            part = part.strip()
            if "=" not in part:
                continue
            k, v = part.split("=", 1)
            if k.strip() == name:
                val = v.strip()
                if len(val) >= 2 and val[0] == '"' and val[-1] == '"':
                    val = val[1:-1]
                return val
    return ""


def _peer_is_trusted_proxy(handler, environ=None):
    nets = _trusted_networks(environ)
    if not nets:
        return False
    peer_raw = handler.client_address[0] if getattr(handler, "client_address", None) else "127.0.0.1"
    peer = _clean_ip(peer_raw) or str(peer_raw)
    try:
        peer_addr = ipaddress.ip_address(peer)
    except ValueError:
        return False
    return any(peer_addr in net for net in nets)


def is_secure_request(handler, http_mod, environ=None):
    """判断当前请求是否位于 HTTPS 链路（直连 TLS、ELK_HTTP_CERT、ELK_DOMAIN 或可信反代 X-Forwarded-Proto=https）。"""
    env = os.environ if environ is None else environ
    if env.get("ELK_HTTP_CERT") or (env.get("ELK_DOMAIN") or "").strip():
        return True
    if isinstance(getattr(handler, "connection", None), ssl.SSLSocket):
        return True
    if _peer_is_trusted_proxy(handler, environ=env):
        proto = (handler.headers.get("X-Forwarded-Proto") or "").split(",")[0].strip().lower()
        if proto == "https":
            return True
    return False


def build_session_cookie(token_value, max_age, secure=False):
    attrs = [
        "%s=%s" % (SESSION_COOKIE_NAME, token_value or ""),
        "HttpOnly",
        "SameSite=Strict",
        "Path=/",
        "Max-Age=%d" % max(0, int(max_age)),
    ]
    if secure:
        attrs.append("Secure")
    return "; ".join(attrs)


def is_non_public_host(host):
    """判断主机名/IP 是否为本机回环、未指定通配或链路本地地址（不可用于外部成员连接）。"""
    if not host or not isinstance(host, str):
        return True
    h = host.strip().lower()
    if h.startswith("[") and h.endswith("]"):
        h = h[1:-1]
    if not h or h == "localhost" or h.endswith(".localhost"):
        return True
    try:
        addr = ipaddress.ip_address(h)
    except ValueError:
        return False
    return addr.is_loopback or addr.is_unspecified or addr.is_link_local


def is_container_env(environ=None):
    """判断是否运行在容器内部；容器内网卡通常是网桥内网 IP，不可当作宿主机对外地址。"""
    env = os.environ if environ is None else environ
    if (env.get("ELK_IN_CONTAINER") or "").strip().lower() in ("1", "true", "yes"):
        return True
    if os.path.exists("/.dockerenv") or os.path.exists("/run/.containerenv"):
        return True
    try:
        with open("/proc/1/cgroup", encoding="utf-8", errors="ignore") as f:
            text = f.read(4096).lower()
        return any(tag in text for tag in ("docker", "containerd", "kubepods", "lxc"))
    except OSError:
        return False


def detect_host_ip():
    """在非容器宿主机环境中，通过默认路由方向探测本机非回环出口 IPv4 地址。"""
    for target in (("8.8.8.8", 80), ("1.1.1.1", 80), ("10.255.255.255", 1)):
        sock = None
        try:
            sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
            sock.connect(target)
            ip = sock.getsockname()[0]
        except OSError:
            ip = ""
        finally:
            if sock is not None:
                try:
                    sock.close()
                except OSError:
                    pass
        if ip and not is_non_public_host(ip):
            return ip
    return ""


def _parse_publish(raw, default_port):
    """解析 ELK_HTTP_PUBLISH（如 8765 / 0.0.0.0:8765 / 192.168.1.10:8765），返回 (bind_ip_or_None, port)。"""
    text = (raw or "").strip()
    if not text:
        return None, int(default_port)
    if text.isdigit():
        return None, int(text)
    if text.startswith("[") and "]:" in text:
        host_part, port_part = text[1:].rsplit("]:", 1)
        if port_part.isdigit():
            return host_part.strip(), int(port_part)
    if ":" in text:
        host_part, port_part = text.rsplit(":", 1)
        if port_part.isdigit():
            return host_part.strip(), int(port_part)
    return None, int(default_port)


def _format_origin(scheme, host, port):
    h = host.strip()
    if h.startswith("[") and h.endswith("]"):
        h = h[1:-1]
    h_fmt = "[%s]" % h if ":" in h else h
    _, text = normalize_origin("%s://%s:%d" % (scheme, h_fmt, int(port)))
    return text or ("%s://%s:%d" % (scheme, h_fmt, int(port)))


def resolve_mcp_base_url(handler, http_mod, server_port=None, environ=None):
    """解析对外可访问的 MCP 基础 URL（不含尾部斜杠）。

    优先级：
      1. ELK_MCP_PUBLIC_URL（显式对外 MCP 地址，支持覆盖域名或弹性公网 IP）
      2. ELK_DOMAIN（推导 https://<ELK_DOMAIN>）
      3. ELK_HTTP_ADMIN_ORIGIN 中首个非回环、非通配的 Origin
      4. 请求 Host 头中的非回环、非通配主机
      5. 宿主机发布地址 / 宿主机自动探测 IP（ELK_HTTP_PUBLISH 显式 IP → ELK_HOST_IP → 非容器通配监听本机出口探测）
      6. 回落到当前 Host 或服务监听地址（仅用于纯本机测试/未探测到外部地址时兜底）
    """
    env = os.environ if environ is None else environ
    explicit_mcp = (env.get("ELK_MCP_PUBLIC_URL") or "").strip()
    if explicit_mcp:
        _, text = normalize_origin(explicit_mcp)
        if text:
            return text
    domain = (env.get("ELK_DOMAIN") or "").strip()
    if domain:
        cand = domain if "://" in domain else ("https://" + domain)
        _, text = normalize_origin(cand)
        if text:
            return text
    explicit = (env.get("ELK_HTTP_ADMIN_ORIGIN") or "").strip()
    if explicit:
        for item in explicit.split(","):
            key, text = normalize_origin(item)
            if key and not is_non_public_host(key[1]):
                return text
    scheme = "https" if is_secure_request(handler, http_mod, environ=env) else "http"
    headers = getattr(handler, "headers", None)
    host_hdr = (headers.get("Host") or "").strip() if headers is not None else ""
    host_hdr_key, host_hdr_text = normalize_origin("%s://%s" % (scheme, host_hdr)) if host_hdr else (None, None)
    if host_hdr_key and not is_non_public_host(host_hdr_key[1]):
        return host_hdr_text

    default_port = int(server_port or getattr(http_mod, "PORT", 8765))
    pub_host, pub_port = _parse_publish(env.get("ELK_HTTP_PUBLISH"), default_port)
    for cand_host in (pub_host, (env.get("ELK_HOST_IP") or "").strip()):
        if cand_host and not is_non_public_host(cand_host):
            return _format_origin(scheme, cand_host, pub_port)

    listen_host = (getattr(http_mod, "HOST", "") or "127.0.0.1").strip()
    if listen_host in ("0.0.0.0", "::") and not is_container_env(env):
        detected = detect_host_ip()
        if detected:
            return _format_origin(scheme, detected, pub_port)

    if host_hdr_text:
        return host_hdr_text
    if listen_host == "0.0.0.0":
        listen_host = "127.0.0.1"
    elif listen_host == "::":
        listen_host = "::1"
    return _format_origin(scheme, listen_host, default_port)


def authenticate_admin(handler, http_mod, environ=None):
    """严格具名管理员鉴权：优先校验 Session Cookie，其次兼容具名管理员 Bearer Token；无视 ELK_HTTP_NO_AUTH。
    未携带任何凭据的请求不计入 401 限流，避免页面初始化探测 /api/admin/me 误触发 429。
    返回 (user, err_code, err_msg, extra_headers, ip)。"""
    ip = client_ip(handler, environ)
    blocked, retry_after = RATE_LIMITER.check(ip)
    if blocked:
        return None, 429, "鉴权失败次数过多，请 %d 秒后重试" % retry_after, {"Retry-After": str(retry_after)}, ip

    cookie_token = parse_session_cookie(handler)
    if cookie_token:
        user, _ = admin_users.verify_session(cookie_token, http_mod=http_mod, environ=environ)
        if user:
            return user, None, None, None, ip
        RATE_LIMITER.record_failure(ip)
        clear_hdr = build_session_cookie("", 0, secure=is_secure_request(handler, http_mod, environ=environ))
        return None, 401, "会话已过期或无效，请重新登录", {"Set-Cookie": clear_hdr}, ip

    auth = (handler.headers.get("Authorization") or "").strip()
    if auth:
        token = auth[7:].strip() if auth[:7].lower() == "bearer " else ""
        tokens_store = getattr(http_mod, "TOKENS", None)
        user = tokens_store.lookup(token) if (token and tokens_store is not None) else None
        if not user or not user.get("name") or user.get("name") == "anonymous":
            RATE_LIMITER.record_failure(ip)
            msg = ("未配置成员 token 表，无法登录管理控制台"
                   if tokens_store is None else "未授权：请提供有效的管理员 Bearer token")
            return None, 401, msg, {"WWW-Authenticate": 'Bearer realm="elk-admin"'}, ip
        if user.get("admin") is not True:
            return None, 403, "无权限：管理控制台仅限管理员（admin=true）访问", None, ip
        result_user = dict(user)
        result_user["auth_mode"] = "bearer"
        result_user["must_change_password"] = False
        return result_user, None, None, None, ip

    return None, 401, "未授权：请先登录管理控制台", {"WWW-Authenticate": 'Bearer realm="elk-admin"'}, ip


def check_auth_origin(handler, http_mod, environ=None):
    """登录/登出同源校验：允许已配置的公开 Origin，或当浏览器发送 Origin 时精确匹配请求 Host；拒绝跨站 Origin。"""
    headers = getattr(handler, "headers", None)
    origin = headers.get("Origin") if headers is not None else None
    if origin is None:
        fetch_site = (headers.get("Sec-Fetch-Site") or "").strip().lower() if headers is not None else ""
        if fetch_site and fetch_site not in ("same-origin", "none"):
            return "Origin 校验失败：拒绝跨站登录请求"
        return None
    origin_key, _ = normalize_origin(origin)
    if not origin_key:
        return "Origin 校验失败：Origin 格式无效"
    server_port = handler.server.server_address[1] if getattr(handler, "server", None) else None
    policy = resolve_admin_origins(http_mod, server_port=server_port, environ=environ)
    if origin_key in policy["keys"]:
        return None
    host_hdr = (headers.get("Host") or "").strip() if headers is not None else ""
    if host_hdr:
        if is_secure_request(handler, http_mod, environ=environ) and origin_key[0] != "https":
            return "Origin 校验失败：HTTPS 环境拒绝非 HTTPS Origin"
        host_key, _ = normalize_origin("%s://%s" % (origin_key[0], host_hdr))
        if host_key and host_key == origin_key:
            return None
    return "Origin 校验失败：登录/登出仅允许同源请求"


def check_write_origin(handler, http_mod, method, environ=None):
    """管理写接口要求精确匹配配置的公开 Origin；缺失、null 或不匹配均 403。"""
    if method not in ("POST", "PATCH", "DELETE", "PUT"):
        return None
    server_port = handler.server.server_address[1] if getattr(handler, "server", None) else None
    policy = resolve_admin_origins(http_mod, server_port=server_port, environ=environ)
    if not policy["write_enabled"]:
        return policy["hint"] or "未配置管理控制台公开 Origin，拒绝写操作"
    origin = handler.headers.get("Origin")
    key, _ = normalize_origin(origin)
    if not key or key not in policy["keys"]:
        return "Origin 校验失败：管理写接口要求精确匹配允许的公开 Origin"
    return None


def _tokens_writable_info(http_mod):
    path = getattr(http_mod, "TOKENS_FILE", "") or ""
    ucfg_path = unified_config.config_path()
    if ucfg_path and path and os.path.abspath(path) == ucfg_path:
        return unified_config.storage_info()
    if not path:
        return {"writable": False, "path": "", "reason": "未设置 ELK_HTTP_TOKENS_FILE（当前仅使用环境变量）"}
    if os.path.exists(path):
        writable = os.access(path, os.W_OK) and os.access(os.path.dirname(os.path.abspath(path)), os.W_OK)
        return {"writable": writable, "path": path, "reason": "" if writable else "tokens 文件不可写（可能为只读挂载）"}
    parent = os.path.dirname(os.path.abspath(path))
    writable = os.path.isdir(parent) and os.access(parent, os.W_OK)
    return {"writable": writable, "path": path, "reason": "" if writable else "tokens 目录不存在或不可写"}
