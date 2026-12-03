"""管理控制台系统管理员账号与服务端 SQLite 会话管理（纯 Python 标准库）。"""
import base64
from contextlib import closing
from datetime import datetime, timezone
import hashlib
import hmac
import json
import logging
import math
import os
import re
import secrets
import sqlite3
import tempfile
import threading
import time

import code_core as code
import unified_config


DEFAULT_SESSION_TTL = 28800
MIN_SESSION_TTL = 300
MAX_SESSION_TTL = 30 * 86400
SCRYPT_N = 16384
SCRYPT_R = 8
SCRYPT_P = 1
SCRYPT_DKLEN = 32
PBKDF2_ITERS = 600000
PBKDF2_DKLEN = 32
CLEANUP_INTERVAL_SEC = 300.0
LAST_SEEN_UPDATE_INTERVAL = 30.0

USERNAME_RE = re.compile(r"^[A-Za-z0-9._@-]{1,64}$")
# 易读字符集：去掉易混淆的 0/O/1/l/I
_PWD_UPPER = "ABCDEFGHJKLMNPQRSTUVWXYZ"
_PWD_LOWER = "abcdefghijkmnopqrstuvwxyz"
_PWD_DIGITS = "23456789"
_PWD_ALL = _PWD_UPPER + _PWD_LOWER + _PWD_DIGITS

_USERS_LOCK = threading.RLock()
_SESSIONS_LOCK = threading.Lock()
_SETUP_LOCK = threading.Lock()
_SETUP_TOKEN_STATE = {"sha256": None, "plain": None, "path": None}
_INITIALIZED_DBS = set()
_LAST_CLEANUP = {}


def _utc_now_iso():
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _cache_dir(environ=None):
    if environ is not None and environ.get("ELK_CODE_CACHE"):
        path = os.path.expanduser(environ["ELK_CODE_CACHE"])
        os.makedirs(path, exist_ok=True)
        return path
    return code._cache_dir(code.load_code_config())


def _chmod_0600(path):
    if os.name == "nt":
        return
    try:
        if (os.stat(path).st_mode & 0o777) != 0o600:
            os.chmod(path, 0o600)
    except OSError:
        pass


def get_session_ttl(environ=None):
    env = os.environ if environ is None else environ
    if unified_config.is_enabled(environ=env):
        http_cfg = unified_config.get_http_section(environ=env)
        if http_cfg.get("admin_session_ttl") not in (None, ""):
            try:
                val = int(http_cfg["admin_session_ttl"])
                return max(MIN_SESSION_TTL, min(MAX_SESSION_TTL, val))
            except (TypeError, ValueError):
                pass
    raw = (env.get("ELK_ADMIN_SESSION_TTL") or "").strip()
    if not raw:
        return DEFAULT_SESSION_TTL
    try:
        val = int(raw)
    except ValueError:
        return DEFAULT_SESSION_TTL
    return max(MIN_SESSION_TTL, min(MAX_SESSION_TTL, val))


def validate_username(username):
    if not isinstance(username, str):
        return "用户名无效"
    s = username.strip()
    if not s or s == "anonymous" or not USERNAME_RE.match(s):
        return "用户名仅支持 1-64 位字母、数字及 . _ @ -，且不能为 anonymous"
    return None


def validate_password_policy(password):
    if not isinstance(password, str) or len(password) < 10:
        return "密码长度至少为 10 位"
    has_letter = any(("a" <= ch <= "z") or ("A" <= ch <= "Z") for ch in password)
    has_digit = any("0" <= ch <= "9" for ch in password)
    if not (has_letter and has_digit):
        return "密码须同时包含英文字母和数字"
    return None


def generate_initial_password(length=16):
    size = max(12, int(length))
    chars = [
        secrets.choice(_PWD_UPPER),
        secrets.choice(_PWD_LOWER),
        secrets.choice(_PWD_DIGITS),
    ]
    chars.extend(secrets.choice(_PWD_ALL) for _ in range(size - len(chars)))
    # Fisher-Yates shuffle using secrets.randbelow
    for i in range(len(chars) - 1, 0, -1):
        j = secrets.randbelow(i + 1)
        chars[i], chars[j] = chars[j], chars[i]
    return "".join(chars)


def hash_password(password):
    """使用标准库 scrypt 生成加盐密码哈希；缺失 scrypt 时自动回退 PBKDF2-SHA256。"""
    if not isinstance(password, str) or not password:
        raise ValueError("密码不能为空")
    salt = os.urandom(16)
    pwd_bytes = password.encode("utf-8")
    scrypt_fn = getattr(hashlib, "scrypt", None)
    if callable(scrypt_fn):
        try:
            dk = scrypt_fn(pwd_bytes, salt=salt, n=SCRYPT_N, r=SCRYPT_R, p=SCRYPT_P, dklen=SCRYPT_DKLEN)
            salt_b64 = base64.b64encode(salt).decode("ascii")
            hash_b64 = base64.b64encode(dk).decode("ascii")
            return "scrypt$%d$%d$%d$%s$%s" % (SCRYPT_N, SCRYPT_R, SCRYPT_P, salt_b64, hash_b64)
        except (AttributeError, ValueError):
            pass
    dk = hashlib.pbkdf2_hmac("sha256", pwd_bytes, salt, PBKDF2_ITERS, dklen=PBKDF2_DKLEN)
    salt_b64 = base64.b64encode(salt).decode("ascii")
    hash_b64 = base64.b64encode(dk).decode("ascii")
    return "pbkdf2_sha256$%d$%s$%s" % (PBKDF2_ITERS, salt_b64, hash_b64)


def _parse_password_hash(stored_hash):
    if not isinstance(stored_hash, str) or not stored_hash:
        return None
    parts = stored_hash.strip().split("$")
    if len(parts) == 6 and parts[0] == "scrypt":
        try:
            n, r, p = int(parts[1]), int(parts[2]), int(parts[3])
            if n < 2 or (n & (n - 1)) != 0 or n > (1 << 20) or r < 1 or r > 64 or p < 1 or p > 16:
                return None
            salt = base64.b64decode(parts[4].encode("ascii"), validate=True)
            digest = base64.b64decode(parts[5].encode("ascii"), validate=True)
            if len(salt) < 8 or len(digest) < 16:
                return None
            return ("scrypt", (n, r, p), salt, digest)
        except (ValueError, TypeError):
            return None
    if len(parts) == 4 and parts[0] == "pbkdf2_sha256":
        try:
            iters = int(parts[1])
            if iters < 10000 or iters > 5000000:
                return None
            salt = base64.b64decode(parts[2].encode("ascii"), validate=True)
            digest = base64.b64decode(parts[3].encode("ascii"), validate=True)
            if len(salt) < 8 or len(digest) < 16:
                return None
            return ("pbkdf2_sha256", (iters,), salt, digest)
        except (ValueError, TypeError):
            return None
    return None


def is_valid_password_hash(stored_hash):
    return _parse_password_hash(stored_hash) is not None


def verify_password(password, stored_hash):
    if not isinstance(password, str) or not password:
        return False
    parsed = _parse_password_hash(stored_hash)
    if not parsed:
        return False
    algo, params, salt, expected = parsed
    pwd_bytes = password.encode("utf-8")
    try:
        if algo == "scrypt":
            scrypt_fn = getattr(hashlib, "scrypt", None)
            if not callable(scrypt_fn):
                return False
            n, r, p = params
            derived = scrypt_fn(pwd_bytes, salt=salt, n=n, r=r, p=p, dklen=len(expected))
        else:
            (iters,) = params
            derived = hashlib.pbkdf2_hmac("sha256", pwd_bytes, salt, iters, dklen=len(expected))
    except (ValueError, OverflowError, MemoryError):
        return False
    return hmac.compare_digest(derived, expected)


def users_file_path(http_mod=None, environ=None):
    env = os.environ if environ is None else environ
    explicit = (env.get("ELK_ADMIN_USERS_FILE") or "").strip()
    if explicit:
        return os.path.expanduser(explicit)
    ucfg = unified_config.config_path(environ=env)
    if ucfg:
        return ucfg
    tokens_file = ""
    if http_mod is not None:
        tokens_file = (getattr(http_mod, "TOKENS_FILE", "") or "").strip()
    if not tokens_file:
        tokens_file = (env.get("ELK_HTTP_TOKENS_FILE") or "").strip()
    if tokens_file:
        return os.path.join(os.path.dirname(os.path.abspath(os.path.expanduser(tokens_file))), "admin_users.json")
    return os.path.join(_cache_dir(env), "admin_users.json")


def _using_unified_users(path, environ=None):
    ucfg = unified_config.config_path(environ=environ)
    return bool(ucfg and path and os.path.abspath(path) == ucfg)


def _normalize_user_records(raw_users):
    out = []
    mutated = False
    for item in raw_users:
        if not isinstance(item, dict):
            continue
        username = (item.get("username") or "").strip()
        if not username:
            continue
        pw_hash = item.get("password_hash") or ""
        plain_pw = item.get("password")
        if not pw_hash and isinstance(plain_pw, str) and plain_pw:
            pw_hash = hash_password(plain_pw)
            mutated = True
        elif isinstance(plain_pw, str) and pw_hash:
            mutated = True
        if not pw_hash:
            continue
        out.append({
            "username": username,
            "password_hash": pw_hash,
            "session_version": item.get("session_version", ""),
            "prod": item.get("prod") is True,
            "code": item.get("code") is not False,
            "disabled": item.get("disabled") is True,
            "must_change_password": item.get("must_change_password") is True,
            "created_at": item.get("created_at") or "",
            "updated_at": item.get("updated_at") or "",
        })
    return out, mutated


def _read_users_file(path, environ=None):
    if _using_unified_users(path, environ=environ):
        if not path or not os.path.isfile(path):
            return []
        raw_users = unified_config.get_admin_users(environ=environ)
        out, mutated = _normalize_user_records(raw_users)
        if mutated and unified_config.storage_info(environ=environ)["writable"]:
            unified_config.save_admin_users(out, environ=environ)
        return out
    if not path or not os.path.isfile(path):
        return []
    with open(path, encoding="utf-8") as f:
        doc = json.load(f)
    raw_users = doc.get("users", []) if isinstance(doc, dict) else (doc if isinstance(doc, list) else [])
    out, _ = _normalize_user_records(raw_users)
    return out


def _write_users_file(path, users, environ=None):
    if _using_unified_users(path, environ=environ):
        unified_config.save_admin_users(users, environ=environ)
        return
    parent = os.path.dirname(os.path.abspath(path))
    os.makedirs(parent, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=parent, prefix=".admin_users.", suffix=".tmp")
    try:
        if os.name != "nt":
            try:
                os.fchmod(fd, 0o600)
            except OSError:
                pass
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump({"users": users}, f, ensure_ascii=False, indent=2)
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


def ensure_bootstrap(http_mod=None, environ=None):
    """当尚无已配置管理员时，若环境变量配置了初始密码或哈希则自动落盘初始化。返回初始化的用户名或 None。"""
    env = os.environ if environ is None else environ
    path = users_file_path(http_mod=http_mod, environ=env)
    unified_mode = _using_unified_users(path, environ=env)
    with _USERS_LOCK:
        if unified_mode:
            unified_config.ensure_migrated(environ=env)
            if _read_users_file(path, environ=env):
                return None
        elif os.path.exists(path):
            return None
        pw_hash = (env.get("ELK_ADMIN_PASSWORD_HASH") or "").strip()
        pw_plain = env.get("ELK_ADMIN_PASSWORD") or ""
        if not pw_hash and not pw_plain:
            return None
        username = (env.get("ELK_ADMIN_USERNAME") or "admin").strip() or "admin"
        err = validate_username(username)
        if err:
            raise ValueError("ELK_ADMIN_USERNAME 无效: %s" % err)
        if pw_hash:
            if not is_valid_password_hash(pw_hash):
                raise ValueError("ELK_ADMIN_PASSWORD_HASH 格式无效")
            final_hash = pw_hash
        else:
            final_hash = hash_password(pw_plain)
        now_iso = _utc_now_iso()
        record = {
            "username": username,
            "password_hash": final_hash,
            "prod": True,
            "code": True,
            "disabled": False,
            "must_change_password": False,
            "created_at": now_iso,
            "updated_at": now_iso,
        }
        _write_users_file(path, [record], environ=env)
        return username


def _to_auth_user(record, auth_mode="session", session_sha256=None):
    user = {
        "name": record["username"],
        "username": record["username"],
        "admin": True,
        "prod": bool(record.get("prod")),
        "code": bool(record.get("code")),
        "disabled": bool(record.get("disabled")),
        "must_change_password": bool(record.get("must_change_password")),
        "auth_mode": auth_mode,
        "session_version": record.get("session_version", ""),
    }
    if session_sha256:
        user["session_sha256"] = session_sha256
    return user


def list_users(http_mod=None, environ=None):
    env = os.environ if environ is None else environ
    ensure_bootstrap(http_mod=http_mod, environ=env)
    path = users_file_path(http_mod=http_mod, environ=env)
    with _USERS_LOCK:
        rows = _read_users_file(path, environ=env)
    return [{
        "username": r["username"],
        "prod": r["prod"],
        "code": r["code"],
        "disabled": r["disabled"],
        "must_change_password": r["must_change_password"],
        "created_at": r["created_at"],
        "updated_at": r["updated_at"],
    } for r in rows]


def has_configured_users(http_mod=None, environ=None):
    env = os.environ if environ is None else environ
    try:
        ensure_bootstrap(http_mod=http_mod, environ=env)
    except ValueError:
        return False
    path = users_file_path(http_mod=http_mod, environ=env)
    with _USERS_LOCK:
        try:
            rows = _read_users_file(path, environ=env)
        except (OSError, ValueError):
            return False
    return any(not r["disabled"] for r in rows)


def has_active_admin(http_mod=None, environ=None):
    return has_configured_users(http_mod=http_mod, environ=environ)


def get_user(username, http_mod=None, environ=None):
    env = os.environ if environ is None else environ
    ensure_bootstrap(http_mod=http_mod, environ=env)
    path = users_file_path(http_mod=http_mod, environ=env)
    target = (username or "").strip()
    if not target:
        return None
    with _USERS_LOCK:
        try:
            rows = _read_users_file(path, environ=env)
        except (OSError, ValueError):
            return None
        for r in rows:
            if r["username"] == target:
                return dict(r)
    return None


def set_user_password(username, password=None, password_hash=None, prod=None, code=None,
                      disabled=None, must_change_password=False, http_mod=None, environ=None):
    """创建或更新管理员密码，并吊销该账号既有会话。"""
    env = os.environ if environ is None else environ
    err = validate_username(username)
    if err:
        raise ValueError(err)
    uname = username.strip()
    if password_hash is not None:
        if not is_valid_password_hash(password_hash):
            raise ValueError("密码哈希格式无效")
        final_hash = password_hash
    else:
        if not isinstance(password, str) or not password:
            raise ValueError("密码不能为空")
        final_hash = hash_password(password)
    path = users_file_path(http_mod=http_mod, environ=env)
    now_iso = _utc_now_iso()
    with _USERS_LOCK:
        rows = _read_users_file(path, environ=env) if os.path.exists(path) else []
        existing = next((r for r in rows if r["username"] == uname), None)
        if existing is not None:
            existing["password_hash"] = final_hash
            existing["session_version"] = secrets.token_hex(16)
            for key, value in (("prod", prod), ("code", code), ("disabled", disabled)):
                if value is not None:
                    existing[key] = bool(value)
            existing["must_change_password"] = bool(must_change_password)
            existing["updated_at"] = now_iso
            result = dict(existing)
        else:
            record = {
                "username": uname,
                "password_hash": final_hash,
                "prod": True if prod is None else bool(prod),
                "code": True if code is None else bool(code),
                "disabled": bool(disabled),
                "must_change_password": bool(must_change_password),
                "created_at": now_iso,
                "updated_at": now_iso,
            }
            rows.append(record)
            result = dict(record)
        _write_users_file(path, rows, environ=env)
    clear_setup_token(environ=env)
    try:
        revoke_all_sessions(uname, environ=env)
    except (sqlite3.Error, OSError):
        logging.warning("旧会话已按版本失效，但 SQLite 会话记录清理失败")
    return result


def authenticate_password(username, password, http_mod=None, environ=None):
    """校验用户名密码。返回 (user_dict_or_None, reason_code, error_message)。"""
    env = os.environ if environ is None else environ
    try:
        ensure_bootstrap(http_mod=http_mod, environ=env)
    except ValueError as exc:
        return None, "unconfigured", str(exc)
    path = users_file_path(http_mod=http_mod, environ=env)
    with _USERS_LOCK:
        try:
            rows = _read_users_file(path, environ=env)
        except (OSError, ValueError):
            return None, "unconfigured", "管理员账号配置无法读取，请联系运维排查"
    if not rows:
        return None, "unconfigured", "尚未配置管理员账号，请使用启动日志中的 Setup Token 在页面初始化"
    uname = (username or "").strip()
    record = next((r for r in rows if r["username"] == uname), None)
    if record is None:
        # 执行一次虚拟校验，减少用户名探测的耗时差异
        verify_password(password or "dummy", rows[0]["password_hash"])
        return None, "invalid", "用户名或密码错误"
    if not verify_password(password, record["password_hash"]):
        return None, "invalid", "用户名或密码错误"
    if record["disabled"]:
        return None, "disabled", "该管理员账号已停用"
    return _to_auth_user(record, auth_mode="session"), "ok", None


def change_password(username, current_password, new_password, keep_session_sha256=None,
                    http_mod=None, environ=None):
    """校验原密码并更新为新密码，清除 must_change_password，并吊销其他设备会话。返回 (ok, err_msg)。"""
    env = os.environ if environ is None else environ
    policy_err = validate_password_policy(new_password)
    if policy_err:
        return False, policy_err
    path = users_file_path(http_mod=http_mod, environ=env)
    uname = (username or "").strip()
    with _USERS_LOCK:
        if not os.path.exists(path):
            return False, "管理员账号不存在"
        rows = _read_users_file(path, environ=env)
        record = next((r for r in rows if r["username"] == uname), None)
        if not record or record["disabled"]:
            return False, "管理员账号不存在或已停用"
        if not verify_password(current_password, record["password_hash"]):
            return False, "当前密码错误"
        record["password_hash"] = hash_password(new_password)
        record["must_change_password"] = False
        record["updated_at"] = _utc_now_iso()
        _write_users_file(path, rows, environ=env)
    if keep_session_sha256:
        revoke_other_sessions(uname, keep_session_sha256, environ=env)
    else:
        revoke_all_sessions(uname, environ=env)
    return True, None


# ---- SQLite Session Store ----

def sessions_db_path(environ=None):
    return os.path.join(_cache_dir(environ), "admin_sessions.db")


def _open_sessions_db(environ=None):
    path = sessions_db_path(environ)
    os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
    need_init = path not in _INITIALIZED_DBS or not os.path.exists(path)
    conn = sqlite3.connect(path, timeout=5.0)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA busy_timeout=5000")
    if need_init:
        with _SESSIONS_LOCK:
            if path not in _INITIALIZED_DBS or not os.path.exists(path):
                conn.execute("PRAGMA journal_mode=WAL")
                conn.execute("PRAGMA synchronous=NORMAL")
                conn.execute("""
                    CREATE TABLE IF NOT EXISTS admin_sessions (
                        token_sha256 TEXT PRIMARY KEY,
                        username TEXT NOT NULL,
                        created_at REAL NOT NULL,
                        expires_at REAL NOT NULL,
                        last_seen REAL NOT NULL,
                        ip TEXT,
                        user_agent TEXT
                    )
                """)
                conn.execute("CREATE INDEX IF NOT EXISTS idx_admin_sessions_username ON admin_sessions(username)")
                conn.execute("CREATE INDEX IF NOT EXISTS idx_admin_sessions_expires ON admin_sessions(expires_at)")
                conn.commit()
                _chmod_0600(path)
                _INITIALIZED_DBS.add(path)
    return conn, path


def _token_sha256(plain_token):
    return hashlib.sha256(plain_token.encode("utf-8")).hexdigest()


def _maybe_cleanup_expired(conn, path, now):
    with _SESSIONS_LOCK:
        last = _LAST_CLEANUP.get(path, 0.0)
        if now - last < CLEANUP_INTERVAL_SEC:
            return
        _LAST_CLEANUP[path] = now
    conn.execute("DELETE FROM admin_sessions WHERE expires_at <= ?", (now,))
    conn.commit()


def cleanup_expired_sessions(now=None, environ=None):
    ts = time.time() if now is None else float(now)
    conn, _ = _open_sessions_db(environ)
    with closing(conn):
        cur = conn.execute("DELETE FROM admin_sessions WHERE expires_at <= ?", (ts,))
        conn.commit()
        return cur.rowcount


def create_session(username, ip="", user_agent="", ttl=None, environ=None, now=None, session_version=None):
    """创建 256-bit 随机 Session，仅在 SQLite 中保存其 SHA-256 摘要。返回 (plain_token, token_sha256, ttl_sec)。"""
    ttl_sec = get_session_ttl(environ) if ttl is None else max(MIN_SESSION_TTL, int(ttl))
    ts = time.time() if now is None else float(now)
    if session_version is None:
        record = get_user(username, environ=environ) or {}
        session_version = record.get("session_version", "")
    plain = secrets.token_urlsafe(32)
    if session_version:
        plain = session_version + "." + plain
    digest = _token_sha256(plain)
    ua = (user_agent or "")[:256]
    conn, path = _open_sessions_db(environ)
    with closing(conn):
        _maybe_cleanup_expired(conn, path, ts)
        conn.execute(
            """INSERT INTO admin_sessions (token_sha256, username, created_at, expires_at, last_seen, ip, user_agent)
               VALUES (?, ?, ?, ?, ?, ?, ?)""",
            (digest, username, ts, ts + ttl_sec, ts, str(ip or "")[:64], ua),
        )
        conn.commit()
    return plain, digest, ttl_sec


def verify_session(plain_token, http_mod=None, environ=None, now=None):
    """校验 Session Cookie：检查存在性、未过期且对应账号仍存在且未停用。返回 (user_dict, session_sha256) 或 (None, None)。"""
    if not isinstance(plain_token, str) or not plain_token or len(plain_token) > 256:
        return None, None
    ts = time.time() if now is None else float(now)
    digest = _token_sha256(plain_token)
    try:
        conn, path = _open_sessions_db(environ)
    except (sqlite3.Error, OSError):
        return None, None
    with closing(conn):
        _maybe_cleanup_expired(conn, path, ts)
        row = conn.execute(
            "SELECT token_sha256, username, expires_at, last_seen FROM admin_sessions WHERE token_sha256 = ?",
            (digest,),
        ).fetchone()
        if row is None:
            return None, None
        if float(row["expires_at"]) <= ts:
            conn.execute("DELETE FROM admin_sessions WHERE token_sha256 = ?", (digest,))
            conn.commit()
            return None, None
        username = row["username"]
        record = get_user(username, http_mod=http_mod, environ=environ)
        # 旧版会话没有版本前缀，直到账号首次重置密码仍然有效。
        version, _, _ = plain_token.rpartition(".")
        if not record or record["disabled"] or version != record.get("session_version", ""):
            return None, None
        if ts - float(row["last_seen"]) >= LAST_SEEN_UPDATE_INTERVAL:
            conn.execute("UPDATE admin_sessions SET last_seen = ? WHERE token_sha256 = ?", (ts, digest))
            conn.commit()
        return _to_auth_user(record, auth_mode="session", session_sha256=digest), digest


def revoke_session(plain_token=None, token_sha256=None, environ=None):
    digest = token_sha256 or (_token_sha256(plain_token) if plain_token else "")
    if not digest:
        return False
    conn, _ = _open_sessions_db(environ)
    with closing(conn):
        cur = conn.execute("DELETE FROM admin_sessions WHERE token_sha256 = ?", (digest,))
        conn.commit()
        return cur.rowcount > 0


def revoke_other_sessions(username, keep_sha256, environ=None):
    conn, _ = _open_sessions_db(environ)
    with closing(conn):
        cur = conn.execute(
            "DELETE FROM admin_sessions WHERE username = ? AND token_sha256 != ?",
            (username, keep_sha256 or ""),
        )
        conn.commit()
        return cur.rowcount


def revoke_all_sessions(username, environ=None):
    conn, _ = _open_sessions_db(environ)
    with closing(conn):
        cur = conn.execute("DELETE FROM admin_sessions WHERE username = ?", (username,))
        conn.commit()
        return cur.rowcount


def _setup_token_file(environ=None):
    return os.path.join(_cache_dir(environ), ".admin_setup_token")


def _write_setup_digest(path, digest):
    parent = os.path.dirname(os.path.abspath(path))
    os.makedirs(parent, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=parent, prefix=".setup_tok.", suffix=".tmp")
    try:
        if os.name != "nt":
            try:
                os.fchmod(fd, 0o600)
            except OSError:
                pass
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write(digest + "\n")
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


def ensure_setup_token(http_mod=None, environ=None):
    """尚未配置管理员时生成一次性 Setup Token，返回明文供服务日志打印；已配置则返回 None。"""
    env = os.environ if environ is None else environ
    if has_configured_users(http_mod=http_mod, environ=env):
        clear_setup_token(environ=env)
        return None
    preset = (env.get("ELK_ADMIN_SETUP_TOKEN") or "").strip()
    token_path = _setup_token_file(env)
    with _SETUP_LOCK:
        if preset:
            digest = _token_sha256(preset)
            _SETUP_TOKEN_STATE.update(sha256=digest, plain=preset, path=token_path)
            _write_setup_digest(token_path, digest)
            return preset
        if _SETUP_TOKEN_STATE["plain"] and _SETUP_TOKEN_STATE["path"] == token_path:
            return _SETUP_TOKEN_STATE["plain"]
        plain = secrets.token_urlsafe(24)
        digest = _token_sha256(plain)
        _SETUP_TOKEN_STATE.update(sha256=digest, plain=plain, path=token_path)
        _write_setup_digest(token_path, digest)
        return plain


def clear_setup_token(environ=None):
    env = os.environ if environ is None else environ
    token_path = _setup_token_file(env)
    with _SETUP_LOCK:
        _SETUP_TOKEN_STATE.update(sha256=None, plain=None, path=None)
        try:
            if os.path.exists(token_path):
                os.unlink(token_path)
        except OSError:
            pass


def _verify_setup_token(candidate, environ=None):
    if not isinstance(candidate, str) or not candidate.strip():
        return False
    env = os.environ if environ is None else environ
    cand_digest = _token_sha256(candidate.strip())
    preset = (env.get("ELK_ADMIN_SETUP_TOKEN") or "").strip()
    if preset and hmac.compare_digest(_token_sha256(preset), cand_digest):
        return True
    token_path = _setup_token_file(env)
    expected = None
    if _SETUP_TOKEN_STATE["sha256"] and _SETUP_TOKEN_STATE["path"] == token_path:
        expected = _SETUP_TOKEN_STATE["sha256"]
    elif os.path.isfile(token_path):
        try:
            expected = open(token_path, encoding="utf-8").read().strip()
        except OSError:
            expected = None
    if not expected:
        return False
    return hmac.compare_digest(expected, cand_digest)


def complete_initial_setup(setup_token, username, password, http_mod=None, environ=None):
    """校验一次性 Setup Token 并完成首个管理员账号初始化。返回 (status_code, err_msg, user_dict)。"""
    env = os.environ if environ is None else environ
    with _USERS_LOCK:
        if has_configured_users(http_mod=http_mod, environ=env):
            return "already_configured", "管理员账号已初始化，请直接登录", None
        with _SETUP_LOCK:
            if not _verify_setup_token(setup_token, environ=env):
                return "invalid_token", "初始化令牌无效，请核对服务启动日志中的 Setup Token", None
        u_err = validate_username(username)
        if u_err:
            return "invalid_input", u_err, None
        p_err = validate_password_policy(password)
        if p_err:
            return "invalid_input", p_err, None
        uname = username.strip()
        path = users_file_path(http_mod=http_mod, environ=env)
        now_iso = _utc_now_iso()
        record = {
            "username": uname,
            "password_hash": hash_password(password),
            "session_version": secrets.token_hex(16),
            "prod": True,
            "code": True,
            "disabled": False,
            "must_change_password": False,
            "created_at": now_iso,
            "updated_at": now_iso,
        }
        try:
            existing_rows = _read_users_file(path, environ=env) if os.path.exists(path) else []
            rows = [r for r in existing_rows if r["username"] != uname] + [record]
            _write_users_file(path, rows, environ=env)
        except (OSError, ValueError) as exc:
            return "storage_error", "保存管理员配置失败：%s" % exc, None
        clear_setup_token(environ=env)
        return "ok", None, _to_auth_user(record, auth_mode="session")


def reset_runtime_state():
    with _SESSIONS_LOCK:
        _INITIALIZED_DBS.clear()
        _LAST_CLEANUP.clear()
    with _SETUP_LOCK:
        _SETUP_TOKEN_STATE.update(sha256=None, plain=None, path=None)
    LOGIN_RATE_LIMITER.reset()


# ---- Dual-dimension Login Rate Limiter (IP + username) ----

class _SingleKeyLimiter:
    def __init__(self, max_failures=5, window_sec=300, ban_sec=60, max_entries=10000):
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

    def check(self, key, now=None):
        if not key:
            return False, 0
        now = time.monotonic() if now is None else now
        with self._lock:
            self._maybe_prune(now)
            until = self._bans.get(key, 0.0)
            if until > now:
                return True, max(1, int(math.ceil(until - now)))
            if key in self._bans:
                del self._bans[key]
            return False, 0

    def record_failure(self, key, now=None):
        if not key:
            return False
        now = time.monotonic() if now is None else now
        with self._lock:
            self._maybe_prune(now)
            cutoff = now - self.window_sec
            hist = [t for t in self._fails.get(key, []) if t >= cutoff]
            hist.append(now)
            if len(hist) >= self.max_failures:
                self._bans[key] = now + self.ban_sec
                self._fails.pop(key, None)
                if len(self._bans) > self.max_entries:
                    self._prune(now)
                return True
            self._fails[key] = hist
            if len(self._fails) > self.max_entries:
                self._prune(now)
            return False

    def reset(self):
        with self._lock:
            self._fails.clear()
            self._bans.clear()
            self._last_prune = 0.0


class DualLoginRateLimiter:
    """按客户端 IP 与目标用户名双维度防爆破限流（默认 5 分钟内 5 次失败锁定 60 秒）。"""

    def __init__(self, max_failures=5, window_sec=300, ban_sec=60, max_entries=10000):
        self.ip_limiter = _SingleKeyLimiter(max_failures, window_sec, ban_sec, max_entries)
        self.user_limiter = _SingleKeyLimiter(max_failures, window_sec, ban_sec, max_entries)

    def check(self, ip, username="", now=None):
        ts = time.monotonic() if now is None else now
        ip_blocked, ip_retry = self.ip_limiter.check(ip, now=ts)
        uname = (username or "").strip()
        user_blocked, user_retry = self.user_limiter.check(uname, now=ts) if uname else (False, 0)
        if ip_blocked or user_blocked:
            return True, max(ip_retry, user_retry)
        return False, 0

    def record_failure(self, ip, username="", now=None):
        ts = time.monotonic() if now is None else now
        b1 = self.ip_limiter.record_failure(ip, now=ts)
        uname = (username or "").strip()
        b2 = self.user_limiter.record_failure(uname, now=ts) if uname else False
        return b1 or b2

    def reset(self):
        self.ip_limiter.reset()
        self.user_limiter.reset()


LOGIN_RATE_LIMITER = DualLoginRateLimiter(max_failures=5, window_sec=300, ban_sec=60)
