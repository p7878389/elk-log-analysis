"""统一应用配置中心（config.json）：集中管理 ELK、HTTP、源码分析、管理员、成员 Token 与 GitLab 配置。"""
import copy
import json
import os
import tempfile
import threading


_LOCK = threading.RLock()
_CACHE = {}  # path -> (stat_key, doc)

DEFAULT_HTTP = {
    "host": "127.0.0.1",
    "port": 8765,
    "path": "/mcp",
    "admin_ui": True,
    "admin_origin": "",
    "admin_session_ttl": 28800,
    "allowed_origins": [],
    "trusted_proxies": [],
    "disabled_tools": [],
    "gitnexus_mcp": False,
    "gitnexus_port": 8767,
    "no_auth": False,
    "cert": "",
    "key": "",
    "max_body": 1048576,
}


def reset_cache():
    """清空进程内缓存（供测试隔离使用）。"""
    with _LOCK:
        _CACHE.clear()


def config_path(environ=None):
    """返回统一配置文件路径（未启用 ELK_CONFIG_FILE 时返回 None）。"""
    env = os.environ if environ is None else environ
    raw = (env.get("ELK_CONFIG_FILE") or "").strip()
    if not raw:
        return None
    return os.path.abspath(os.path.expanduser(raw))


def is_enabled(environ=None):
    return config_path(environ=environ) is not None


def _chmod_0600(path):
    if os.name == "nt":
        return
    try:
        if (os.stat(path).st_mode & 0o777) != 0o600:
            os.chmod(path, 0o600)
    except OSError:
        pass


def _stat_key(st):
    return (st.st_mtime_ns, st.st_size, st.st_ino)


def _write_json_atomic(path, doc):
    parent = os.path.dirname(os.path.abspath(path))
    os.makedirs(parent, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=parent, prefix=".config.", suffix=".tmp")
    try:
        if os.name != "nt":
            try:
                os.fchmod(fd, 0o600)
            except OSError:
                pass
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(doc, f, ensure_ascii=False, indent=2)
            f.write("\n")
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, path)
        _chmod_0600(path)
    finally:
        if os.path.exists(tmp):
            try:
                os.unlink(tmp)
            except OSError:
                pass


def _empty_doc():
    return {
        "version": 1,
        "elk": {},
        "http": {},
        "code": {},
        "admin_users": [],
        "tokens": [],
        "external_token_vault": {},
        "member_token_key": "",
        "gitlab": {"sources": []},
    }


def _normalize_doc(raw):
    if not isinstance(raw, dict):
        raise ValueError("统一配置文件顶层必须是 JSON 对象")
    doc = dict(raw)
    doc.setdefault("version", 1)
    if not isinstance(doc.get("elk"), dict):
        doc["elk"] = {}
    if not isinstance(doc.get("http"), dict):
        doc["http"] = {}
    if not isinstance(doc.get("code"), dict):
        doc["code"] = {}
    if not isinstance(doc.get("admin_users"), list):
        doc["admin_users"] = []
    if not isinstance(doc.get("tokens"), list):
        doc["tokens"] = []
    if not isinstance(doc.get("external_token_vault"), dict):
        doc["external_token_vault"] = {}
    if not isinstance(doc.get("member_token_key"), str):
        doc["member_token_key"] = ""
    gitlab = doc.get("gitlab")
    if not isinstance(gitlab, dict):
        gitlab = {}
    if not isinstance(gitlab.get("sources"), list):
        gitlab["sources"] = []
    doc["gitlab"] = gitlab
    return doc


def load(environ=None):
    """读取统一配置文件；未启用或文件不存在时返回空结构（深拷贝）。"""
    path = config_path(environ=environ)
    if not path:
        return _empty_doc()
    with _LOCK:
        try:
            st = os.stat(path)
        except FileNotFoundError:
            _CACHE.pop(path, None)
            return _empty_doc()
        key = _stat_key(st)
        cached = _CACHE.get(path)
        if cached and cached[0] == key:
            return copy.deepcopy(cached[1])
        with open(path, encoding="utf-8") as f:
            raw = json.load(f)
        doc = _normalize_doc(raw)
        _CACHE[path] = (key, doc)
        return copy.deepcopy(doc)


def exists(environ=None):
    path = config_path(environ=environ)
    return bool(path and os.path.isfile(path))


def update(mutator, environ=None):
    """加锁读取并原子更新统一配置文件，返回更新后的文档副本。"""
    path = config_path(environ=environ)
    if not path:
        raise ValueError("未启用 ELK_CONFIG_FILE")
    with _LOCK:
        if os.path.exists(path):
            with open(path, encoding="utf-8") as f:
                doc = _normalize_doc(json.load(f))
        else:
            doc = _empty_doc()
        result = mutator(doc)
        if isinstance(result, dict):
            doc = _normalize_doc(result)
        else:
            doc = _normalize_doc(doc)
        _write_json_atomic(path, doc)
        try:
            _CACHE[path] = (_stat_key(os.stat(path)), doc)
        except OSError:
            _CACHE.pop(path, None)
        return copy.deepcopy(doc)


def storage_info(environ=None):
    """检查统一配置文件是否可写（供 /me 与 /auth/status 提示）。"""
    path = config_path(environ=environ)
    if not path:
        return {"writable": False, "path": "", "reason": "未设置 ELK_CONFIG_FILE"}
    parent = os.path.dirname(os.path.abspath(path))
    if os.path.exists(path):
        writable = os.access(path, os.W_OK) and os.access(parent, os.W_OK)
        return {"writable": writable, "path": path, "reason": "" if writable else "config.json 不可写（可能为只读挂载）"}
    writable = os.path.isdir(parent) and os.access(parent, os.W_OK)
    return {"writable": writable, "path": path, "reason": "" if writable else "配置目录不存在或不可写"}


def _bool_val(value, default):
    if isinstance(value, bool):
        return value
    if value is None or value == "":
        return default
    return str(value).strip().lower() in ("1", "true", "yes", "on")


def _list_val(value):
    if isinstance(value, list):
        return [str(x).strip() for x in value if str(x).strip()]
    if isinstance(value, str):
        return [x.strip() for x in value.split(",") if x.strip()]
    return []


def get_elk_section(environ=None):
    """若 config.json 中配置了有效的 ELK 环境（或已启用页面托管），返回供 elk_core 使用的对象，否则返回 None。"""
    if not exists(environ=environ):
        return None
    elk = load(environ=environ).get("elk") or {}
    envs = elk.get("environments")
    if isinstance(envs, (list, dict)) and (envs or elk.get("managed") is True):
        return elk
    return None


def save_elk_section(elk_doc, environ=None):
    """原子保存统一配置文件中的 elk 配置段。"""
    def _mutate(doc):
        doc["elk"] = dict(elk_doc)
    update(_mutate, environ=environ)


def get_http_settings(environ=None):
    """读取 HTTP 服务相关设置（config.json 优先，缺失字段回落环境变量与默认值）。"""
    env = os.environ if environ is None else environ
    cfg = load(environ=env).get("http") or {}

    def pick_str(key, env_key, default=""):
        if key in cfg and cfg[key] is not None and str(cfg[key]).strip() != "":
            return str(cfg[key]).strip()
        raw = env.get(env_key)
        return raw.strip() if isinstance(raw, str) and raw.strip() else default

    def pick_int(key, env_key, default):
        if key in cfg and cfg[key] not in (None, ""):
            try:
                return int(cfg[key])
            except (TypeError, ValueError):
                pass
        raw = env.get(env_key)
        if raw:
            try:
                return int(raw)
            except ValueError:
                pass
        return default

    def pick_bool(key, env_key, default):
        if key in cfg and cfg[key] not in (None, ""):
            return _bool_val(cfg[key], default)
        if env_key in env and env.get(env_key) != "":
            return _bool_val(env.get(env_key), default)
        return default

    def pick_list(key, env_key):
        if key in cfg and cfg[key] not in (None, ""):
            return _list_val(cfg[key])
        return _list_val(env.get(env_key) or "")

    return {
        "host": pick_str("host", "ELK_HTTP_HOST", DEFAULT_HTTP["host"]),
        "port": pick_int("port", "ELK_HTTP_PORT", DEFAULT_HTTP["port"]),
        "path": "/" + pick_str("path", "ELK_HTTP_PATH", DEFAULT_HTTP["path"]).strip("/"),
        "admin_ui": pick_bool("admin_ui", "ELK_HTTP_ADMIN_UI", DEFAULT_HTTP["admin_ui"]),
        "admin_origin": pick_str("admin_origin", "ELK_HTTP_ADMIN_ORIGIN", ""),
        "domain": pick_str("domain", "ELK_DOMAIN", ""),
        "admin_session_ttl": pick_int("admin_session_ttl", "ELK_ADMIN_SESSION_TTL", DEFAULT_HTTP["admin_session_ttl"]),
        "allowed_origins": [o.rstrip("/") for o in pick_list("allowed_origins", "ELK_HTTP_ALLOWED_ORIGINS")],
        "trusted_proxies": pick_list("trusted_proxies", "ELK_HTTP_TRUSTED_PROXIES"),
        "disabled_tools": set(pick_list("disabled_tools", "ELK_HTTP_DISABLED_TOOLS")),
        "gitnexus_mcp": pick_bool("gitnexus_mcp", "ELK_GITNEXUS_MCP", DEFAULT_HTTP["gitnexus_mcp"]),
        "gitnexus_port": pick_int("gitnexus_port", "ELK_GITNEXUS_PORT", DEFAULT_HTTP["gitnexus_port"]),
        "no_auth": pick_bool("no_auth", "ELK_HTTP_NO_AUTH", DEFAULT_HTTP["no_auth"]),
        "cert": os.path.expanduser(pick_str("cert", "ELK_HTTP_CERT", "")),
        "key": os.path.expanduser(pick_str("key", "ELK_HTTP_KEY", "")),
        "max_body": pick_int("max_body", "ELK_HTTP_MAX_BODY", DEFAULT_HTTP["max_body"]),
    }


def get_http_section(environ=None):
    if not exists(environ=environ):
        return {}
    return load(environ=environ).get("http") or {}


def get_code_section(environ=None):
    if not exists(environ=environ):
        return {}
    return load(environ=environ).get("code") or {}


def get_gitlab_section(environ=None):
    if not exists(environ=environ):
        return {}
    return load(environ=environ).get("gitlab") or {}


def get_admin_users(environ=None):
    return load(environ=environ).get("admin_users") or []


def save_admin_users(users, environ=None):
    def _mutate(doc):
        doc["admin_users"] = list(users)
    update(_mutate, environ=environ)


def get_tokens_doc(environ=None):
    doc = load(environ=environ)
    out = {"tokens": list(doc.get("tokens") or [])}
    vault = doc.get("external_token_vault") or {}
    if vault:
        out["external_token_vault"] = dict(vault)
    return out


def save_tokens_doc(tokens_doc, environ=None):
    def _mutate(doc):
        if isinstance(tokens_doc, dict):
            doc["tokens"] = list(tokens_doc.get("tokens") or [])
            vault = tokens_doc.get("external_token_vault")
            doc["external_token_vault"] = dict(vault) if isinstance(vault, dict) else {}
        elif isinstance(tokens_doc, list):
            doc["tokens"] = list(tokens_doc)
    update(_mutate, environ=environ)


def get_member_token_key(environ=None):
    return (load(environ=environ).get("member_token_key") or "").strip()


def set_member_token_key(key_text, environ=None):
    def _mutate(doc):
        if not (doc.get("member_token_key") or "").strip():
            doc["member_token_key"] = key_text
    updated = update(_mutate, environ=environ)
    return (updated.get("member_token_key") or "").strip()


def get_gitlab_sources(environ=None):
    gl = load(environ=environ).get("gitlab") or {}
    return list(gl.get("sources") or [])


def save_gitlab_sources(rows, environ=None):
    def _mutate(doc):
        doc["gitlab"]["sources"] = list(rows)
    update(_mutate, environ=environ)


def _read_json_safe(path):
    if not path or not os.path.isfile(path):
        return None
    try:
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return None


def ensure_migrated(environ=None):
    """首次启用统一配置且 config.json 尚不存在时，自动把旧分散文件/环境变量合入 config.json。"""
    env = os.environ if environ is None else environ
    path = config_path(environ=env)
    if not path or os.path.exists(path):
        return False
    info = storage_info(environ=env)
    if not info["writable"]:
        return False

    doc = _empty_doc()
    found = False

    # 1. ELK 环境（旧 envs.json）
    legacy_elk_path = os.path.expanduser((env.get("ELK_CONFIG") or "/config/envs.json").strip())
    if os.path.abspath(legacy_elk_path) != path:
        legacy_elk = _read_json_safe(legacy_elk_path)
        if isinstance(legacy_elk, dict) and legacy_elk.get("environments"):
            legacy_elk = dict(legacy_elk)
            legacy_elk.pop("_comment", None)
            doc["elk"] = legacy_elk
            found = True

    # 2. 管理员账号（旧 admin_users.json）
    tokens_file = os.path.expanduser((env.get("ELK_HTTP_TOKENS_FILE") or "/data/tokens.json").strip())
    legacy_users_path = (env.get("ELK_ADMIN_USERS_FILE") or "").strip()
    if not legacy_users_path:
        legacy_users_path = os.path.join(os.path.dirname(os.path.abspath(tokens_file)), "admin_users.json")
    legacy_users = _read_json_safe(os.path.expanduser(legacy_users_path))
    if isinstance(legacy_users, dict) and isinstance(legacy_users.get("users"), list) and legacy_users["users"]:
        doc["admin_users"] = legacy_users["users"]
        found = True

    # 3. 成员 Tokens + 加密密钥（仅迁移文件；环境变量中的 Token 仍随环境配置撤销）
    merged_tokens = []
    seen_sha = set()
    vault = {}
    candidate_token_paths = []
    if tokens_file == "/data/tokens.json":
        candidate_token_paths.append("/config/tokens.json")
    candidate_token_paths.append(tokens_file)
    for tpath in candidate_token_paths:
        tdata = _read_json_safe(tpath)
        if isinstance(tdata, dict):
            if isinstance(tdata.get("external_token_vault"), dict):
                vault.update(tdata["external_token_vault"])
            rows = tdata.get("tokens", [])
        elif isinstance(tdata, list):
            rows = tdata
        else:
            rows = []
        for row in rows:
            if not isinstance(row, dict) or not row.get("name"):
                continue
            key = (row.get("sha256") or row.get("name") or "").lower()
            if key in seen_sha:
                continue
            seen_sha.add(key)
            merged_tokens.append(row)
            found = True
    if merged_tokens:
        doc["tokens"] = merged_tokens
    if vault:
        doc["external_token_vault"] = vault
        found = True

    key_file = os.path.expanduser((env.get("ELK_MEMBER_TOKEN_KEY_FILE") or (tokens_file + ".key")).strip())
    if os.path.isfile(key_file):
        try:
            with open(key_file, encoding="utf-8") as key_stream:
                key_text = key_stream.read().strip()
            if key_text:
                doc["member_token_key"] = key_text
                found = True
        except OSError:
            pass

    # 4. GitLab 来源（旧 cache/gitlab-sources.json）
    cache_dir = os.path.expanduser((env.get("ELK_CODE_CACHE") or "~/.cache/elk-log-analysis").strip())
    legacy_sources = _read_json_safe(os.path.join(cache_dir, "gitlab-sources.json"))
    if isinstance(legacy_sources, list) and legacy_sources:
        doc["gitlab"]["sources"] = legacy_sources
        found = True

    if not found:
        return False
    update(lambda _: doc, environ=env)
    return True
