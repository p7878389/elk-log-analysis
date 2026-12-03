"""ELK 环境配置的页面读取、校验、连通性测试与原子持久化（config.json / envs.json）。"""
import copy
import json
import os
import re
import tempfile
import threading
import time
import urllib.parse

import admin_audit
import admin_overview
import diag
import elk_core as core
import unified_config
from admin_members import RequestError

_LOCK = threading.RLock()
ENV_NAME_RE = re.compile(r"^[a-zA-Z0-9][a-zA-Z0-9_-]{0,63}$")
VALID_TIERS = ("", "dev", "test", "staging", "prod")
VALID_ALIGNS = ("", "deploy", "head")
VALID_MODES = ("es", "kibana")
VALID_AUTH_TYPES = ("none", "basic", "apikey")
SECRET_FIELDS = ("password", "api_key")


def _clean_str(val, label, max_len=2048):
    if val is None:
        return ""
    if not isinstance(val, str) or len(val) > max_len or any(ord(c) < 32 for c in val):
        raise RequestError(400, "%s格式无效" % label)
    return val.strip()


def _clean_str_list(val, label):
    if val is None or val == "":
        return []
    if isinstance(val, str):
        items = [x.strip() for x in val.split(",") if x.strip()]
    elif isinstance(val, list):
        items = [_clean_str(x, label, 256) for x in val if _clean_str(x, label, 256)]
    else:
        raise RequestError(400, "%s须为字符串列表或逗号分隔字符串" % label)
    return list(dict.fromkeys(items))


def _clean_str_dict(val, label):
    if val is None or val == "":
        return {}
    if isinstance(val, str):
        try:
            val = json.loads(val)
        except ValueError as exc:
            raise RequestError(400, "%s不是合法 JSON 对象" % label) from exc
    if not isinstance(val, dict):
        raise RequestError(400, "%s必须是 JSON 对象" % label)
    out = {}
    for k, v in val.items():
        ks = _clean_str(k, label + " 键", 256)
        vs = _clean_str(v, label + " 值", 1024)
        if not ks or not vs:
            raise RequestError(400, "%s的键和值均不能为空" % label)
        out[ks] = vs
    return out


def _clean_related(val):
    if val is None or val == "":
        return "auto"
    if isinstance(val, dict):
        return _clean_str_dict(val, "related")
    if isinstance(val, str):
        s = val.strip()
        if s.lower() in ("auto", ""):
            return "auto"
        if s.lower() in ("off", "false", "0", "no", "none"):
            return "off"
        return _clean_str_dict(s, "related")
    raise RequestError(400, "related 须为 auto、off 或 JSON 对象")


def _clean_url(raw_url):
    url = _clean_str(raw_url, "ELK 地址", 2048).rstrip("/")
    if not url:
        raise RequestError(400, "请填写 ELK / Kibana 地址")
    parsed = urllib.parse.urlsplit(url)
    if (
        parsed.scheme not in ("http", "https")
        or not parsed.hostname
        or parsed.username is not None
        or parsed.password is not None
        or "\\" in url
        or " " in url
    ):
        raise RequestError(400, "请输入合法的 http/https 地址，且不得包含内嵌用户名或密码")
    return url


def _clean_opt_int(val, label, minimum, maximum):
    if val is None or val == "":
        return None
    if isinstance(val, bool) or not isinstance(val, int):
        try:
            val = int(str(val).strip())
        except (TypeError, ValueError) as exc:
            raise RequestError(400, "%s必须是整数" % label) from exc
    if val < minimum or val > maximum:
        raise RequestError(400, "%s须在 %d 到 %d 之间" % (label, minimum, maximum))
    return val


def _clean_opt_bool(val, label):
    if val is None or val == "":
        return None
    if isinstance(val, bool):
        return val
    raise RequestError(400, "%s必须是布尔值" % label)


def _source_info():
    """判断当前 ELK 配置生效来源及页面是否可写。"""
    if os.environ.get("ELK_ENVIRONMENTS") or os.environ.get("ELK_ENVS"):
        return {
            "source": "env",
            "source_label": "环境变量 (ELK_ENVIRONMENTS / ELK_ENVS)",
            "writable": False,
            "path": "",
            "reason": "当前 ELK 环境由环境变量注入，页面仅支持查看与探测",
        }
    if unified_config.is_enabled():
        info = unified_config.storage_info()
        if unified_config.get_elk_section() is None:
            if core.config_from_ccswitch() is not None:
                return {
                    "source": "ccswitch",
                    "source_label": "cc-switch",
                    "writable": False,
                    "path": core.CCSWITCH_DB,
                    "reason": "当前 ELK 环境来自 cc-switch，页面暂不支持修改",
                }
            if os.path.exists(core.CONFIG_PATH):
                path = os.path.abspath(core.CONFIG_PATH)
                parent = os.path.dirname(path)
                writable = os.access(path, os.W_OK) and os.access(parent, os.W_OK)
                return {
                    "source": "file",
                    "source_label": "envs.json",
                    "writable": bool(writable),
                    "path": path,
                    "reason": "" if writable else "envs.json 不可写（可能为只读挂载）",
                }
        return {
            "source": "unified",
            "source_label": "config.json",
            "writable": bool(info["writable"]),
            "path": info["path"],
            "reason": info["reason"],
        }
    if core.config_from_ccswitch() is not None:
        return {
            "source": "ccswitch",
            "source_label": "cc-switch",
            "writable": False,
            "path": core.CCSWITCH_DB,
            "reason": "当前 ELK 环境来自 cc-switch，页面暂不支持修改",
        }
    path = os.path.abspath(core.CONFIG_PATH)
    parent = os.path.dirname(path)
    if os.path.exists(path):
        writable = os.access(path, os.W_OK) and os.access(parent, os.W_OK)
        reason = "" if writable else "envs.json 不可写（可能为只读挂载）"
    else:
        writable = os.path.isdir(parent) and os.access(parent, os.W_OK)
        reason = "" if writable else "配置目录不存在或不可写"
    return {
        "source": "file",
        "source_label": "envs.json",
        "writable": bool(writable),
        "path": path,
        "reason": reason,
    }


def _read_raw_elk(source):
    if source == "unified":
        elk = unified_config.load().get("elk") or {}
        if not isinstance(elk, dict):
            return {"managed": True, "environments": []}
        return dict(elk)
    if source == "file":
        if not os.path.exists(core.CONFIG_PATH):
            return {"environments": []}
        with open(core.CONFIG_PATH, encoding="utf-8") as f:
            data = json.load(f)
        if not isinstance(data, dict):
            raise RequestError(500, "envs.json 顶层必须是 JSON 对象")
        return dict(data)
    return {}


def _write_raw_elk(source, elk_doc):
    if source == "unified":
        doc = dict(elk_doc)
        doc["managed"] = True
        unified_config.save_elk_section(doc)
        return
    if source == "file":
        path = os.path.abspath(core.CONFIG_PATH)
        parent = os.path.dirname(path)
        os.makedirs(parent, exist_ok=True)
        fd, tmp = tempfile.mkstemp(dir=parent, prefix=".envs.", suffix=".tmp")
        try:
            if os.name != "nt":
                try:
                    os.fchmod(fd, 0o600)
                except OSError:
                    pass
            with os.fdopen(fd, "w", encoding="utf-8") as f:
                json.dump(elk_doc, f, ensure_ascii=False, indent=2)
                f.write("\n")
                f.flush()
                os.fsync(f.fileno())
            os.replace(tmp, path)
            if os.name != "nt":
                try:
                    os.chmod(path, 0o600)
                except OSError:
                    pass
        finally:
            if os.path.exists(tmp):
                try:
                    os.unlink(tmp)
                except OSError:
                    pass
        return
    raise RequestError(409, "当前 ELK 配置来源不支持页面写入")


def _secret_meta(ref):
    if not ref:
        return False, "none", ""
    if isinstance(ref, str):
        if ref.startswith("env:") or ref.startswith("keychain:"):
            kind = "env" if ref.startswith("env:") else "keychain"
            return True, kind, ref
        return True, "inline", ""
    if isinstance(ref, dict):
        kind = ref.get("type") or "none"
        if kind == "inline":
            val = ref.get("value") or ""
            return bool(val), "inline" if val else "none", ""
        if kind == "env":
            return True, "env", "env:" + (ref.get("name") or "")
        if kind == "keychain":
            svc = ref.get("service") or "elk-log-analysis"
            acc = ref.get("account") or ""
            return True, "keychain", "keychain:%s/%s" % (svc, acc)
        if kind == "missing":
            return False, "missing", ""
    return False, "none", ""


def _raw_secret_value(raw_env, key):
    if not isinstance(raw_env, dict):
        return ""
    if key in raw_env and raw_env[key] not in (None, ""):
        return raw_env[key]
    auth = raw_env.get("auth")
    if isinstance(auth, dict):
        val = auth.get(key)
        if isinstance(val, dict):
            kind = val.get("type")
            if kind == "inline":
                return val.get("value") or ""
            if kind == "env":
                return "env:" + (val.get("name") or "")
            if kind == "keychain":
                return "keychain:%s/%s" % (val.get("service", "elk-log-analysis"), val.get("account", ""))
        if isinstance(val, str):
            return val
    return ""


def _effective_prod(name, tier, production):
    inferred = tier or core.infer_tier(name) or ""
    return bool(production or inferred == "prod")


def _require_prod_perm(user, is_prod):
    if is_prod and not user.get("prod"):
        raise RequestError(403, "需要生产环境（prod）权限才能配置或操作生产环境")


def _serialize_item(name, env, default_env, editable, raw_env=None):
    mode = env.get("mode", "es")
    url = env.get("kibana_url") if mode == "kibana" else env.get("es_url")
    auth = env.get("auth") or {}
    auth_type = auth.get("type", "none")
    username = ""
    has_secret = False
    secret_kind = "none"
    secret_ref = ""
    if auth_type == "basic":
        raw_user = auth.get("username")
        if isinstance(raw_user, dict):
            _, _, username = _secret_meta(raw_user)
        else:
            username = str(raw_user or "")
        has_secret, secret_kind, secret_ref = _secret_meta(auth.get("password"))
    elif auth_type == "apikey":
        has_secret, secret_kind, secret_ref = _secret_meta(auth.get("api_key"))

    raw_src = raw_env or {}
    # 若列表配置显式写了 tier/branch/align 等则优先展示配置值，否则展示有效值
    tier = raw_src.get("tier") if isinstance(raw_src.get("tier"), str) else (env.get("tier") or "")
    return {
        "name": name,
        "url": url or "",
        "mode": mode,
        "index": env.get("index", "*"),
        "tier": tier,
        "aliases": list(env.get("aliases") or []),
        "production": bool(env.get("production")),
        "disabled": bool(env.get("disabled")),
        "is_default": name == default_env,
        "auth_type": auth_type,
        "username": username,
        "has_secret": has_secret,
        "secret_kind": secret_kind,
        "secret_ref": secret_ref,
        "branch": env.get("branch") or "",
        "align": env.get("align") or "",
        "verify_ssl": bool(env.get("verify_ssl", True)),
        "ca_cert": env.get("ca_cert") or "",
        "kibana_space": env.get("kibana_space") or "",
        "kibana_api": env.get("kibana_api") or "",
        "proxy": env.get("proxy") or "",
        "timeout": env.get("timeout"),
        "max_size": env.get("max_size"),
        "mask": env.get("mask"),
        "auto_index": env.get("auto_index"),
        "columns": list(env.get("columns") or []),
        "follow_keys": list(env.get("follow_keys") or []),
        "related": env.get("related", "auto"),
        "indices": dict(env.get("indices") or {}),
        "fields": dict(env.get("fields") or {}),
        "service_map": dict(env.get("service_map") or {}),
        "editable": bool(editable),
    }


def _find_raw_entry(raw_elk, name):
    envs = raw_elk.get("environments")
    if isinstance(envs, list):
        for idx, item in enumerate(envs):
            if isinstance(item, dict) and (item.get("env") or item.get("name")) == name:
                return "list", idx, item
        return "list", -1, None
    if isinstance(envs, dict):
        return "dict", name, envs.get(name)
    return "list", -1, None


def _mask_entry_for_audit(entry):
    if not isinstance(entry, dict):
        return entry
    out = copy.deepcopy(entry)
    for k in SECRET_FIELDS:
        if k in out and out[k]:
            out[k] = "***"
    if isinstance(out.get("auth"), dict):
        for k in SECRET_FIELDS:
            if out["auth"].get(k):
                out["auth"][k] = "***"
    return out


def _normalize_payload(name, data, existing_raw=None, existing_effective=None, is_partial=False):
    """校验并生成标准化的 list/dict 持久化字段。"""
    base = existing_effective or {}
    raw = existing_raw or {}

    if is_partial:
        mode = base.get("mode", "es")
        url = base.get("kibana_url") if mode == "kibana" else base.get("es_url")
        if "mode" in data:
            mode = _clean_str(data.get("mode"), "mode", 16).lower()
        if "url" in data:
            url = _clean_url(data.get("url"))
    else:
        mode = _clean_str(data.get("mode") or base.get("mode") or "es", "mode", 16).lower()
        url = _clean_url(data.get("url"))

    if mode not in VALID_MODES:
        raise RequestError(400, "mode 仅支持 es 或 kibana")
    if not url:
        raise RequestError(400, "请填写 ELK / Kibana 地址")

    index = _clean_str(data.get("index") if "index" in data else base.get("index", "*"), "默认索引", 512) or "*"
    tier_raw = data.get("tier") if "tier" in data else (raw.get("tier") if isinstance(raw.get("tier"), str) else base.get("tier", ""))
    tier = _clean_str(tier_raw, "环境级别", 32).lower()
    if tier not in VALID_TIERS:
        raise RequestError(400, "环境级别仅支持 dev、test、staging、prod 或自动推断")

    production = bool(data["production"]) if "production" in data else bool(base.get("production", False))
    if tier == "prod" or (not tier and core.infer_tier(name) == "prod"):
        production = True

    disabled = bool(data["disabled"]) if "disabled" in data else bool(base.get("disabled", False))
    is_default = bool(data["is_default"]) if "is_default" in data else bool(data.get("default"))

    aliases = _clean_str_list(data.get("aliases") if "aliases" in data else raw.get("aliases", base.get("aliases", [])), "环境别名")
    if name in aliases:
        aliases = [a for a in aliases if a != name]

    branch = _clean_str(data.get("branch") if "branch" in data else raw.get("branch", base.get("branch", "")), "默认分支", 256)
    align = _clean_str(data.get("align") if "align" in data else raw.get("align", base.get("align", "")), "分支对齐模式", 32).lower()
    if align not in VALID_ALIGNS:
        raise RequestError(400, "align 仅支持 deploy、head 或默认")

    verify_ssl = bool(data["verify_ssl"]) if "verify_ssl" in data else bool(base.get("verify_ssl", True))
    ca_cert = _clean_str(data.get("ca_cert") if "ca_cert" in data else base.get("ca_cert", ""), "CA 证书路径", 512)
    proxy = _clean_str(data.get("proxy") if "proxy" in data else base.get("proxy", ""), "代理地址", 512)
    kibana_space = _clean_str(data.get("kibana_space") if "kibana_space" in data else base.get("kibana_space", ""), "Kibana Space", 128)
    kibana_api = _clean_str(data.get("kibana_api") if "kibana_api" in data else base.get("kibana_api", ""), "Kibana API", 64)

    timeout = _clean_opt_int(data.get("timeout") if "timeout" in data else base.get("timeout"), "超时秒数", 1, 300)
    max_size = _clean_opt_int(data.get("max_size") if "max_size" in data else base.get("max_size"), "最大返回条数", 1, 10000)
    mask = _clean_opt_bool(data.get("mask") if "mask" in data else raw.get("mask", base.get("mask")), "脱敏开关")
    auto_index = _clean_opt_bool(data.get("auto_index") if "auto_index" in data else raw.get("auto_index", base.get("auto_index")), "自动索引开关")

    columns = _clean_str_list(data.get("columns") if "columns" in data else raw.get("columns", base.get("columns", [])), "默认展示列")
    follow_keys = _clean_str_list(data.get("follow_keys") if "follow_keys" in data else raw.get("follow_keys", base.get("follow_keys", [])), "追踪键")
    related = _clean_related(data.get("related") if "related" in data else raw.get("related", base.get("related", "auto")))
    indices = _clean_str_dict(data.get("indices") if "indices" in data else raw.get("indices", base.get("indices", {})), "索引别名")
    fields = _clean_str_dict(data.get("fields") if "fields" in data else raw.get("fields", base.get("fields", {})), "字段映射")
    service_map = _clean_str_dict(data.get("service_map") if "service_map" in data else raw.get("service_map", base.get("service_map", {})), "服务映射")

    # 认证与凭据
    base_auth = base.get("auth") or {}
    auth_type = _clean_str(
        data.get("auth_type") if "auth_type" in data else base_auth.get("type", "none"),
        "认证方式",
        16,
    ).lower()
    if auth_type not in VALID_AUTH_TYPES:
        raise RequestError(400, "auth_type 仅支持 none、basic 或 apikey")

    clear_secret = bool(data.get("clear_secret"))
    username = ""
    password = ""
    api_key = ""

    if auth_type == "basic":
        raw_user = data.get("username") if "username" in data else base_auth.get("username", "")
        if isinstance(raw_user, dict):
            _, _, raw_user = _secret_meta(raw_user)
        username = _clean_str(raw_user, "用户名", 256)
        if not username:
            raise RequestError(400, "Basic 认证须填写用户名")
        if "password" in data:
            password = _clean_str(data.get("password"), "密码", 2048)
        if not password and not clear_secret and base_auth.get("type") == "basic":
            password = _raw_secret_value(raw, "password") or _raw_secret_value({"auth": base_auth}, "password")
    elif auth_type == "apikey":
        if "api_key" in data:
            api_key = _clean_str(data.get("api_key"), "API Key", 2048)
        if not api_key and not clear_secret and base_auth.get("type") == "apikey":
            api_key = _raw_secret_value(raw, "api_key") or _raw_secret_value({"auth": base_auth}, "api_key")
        if not api_key:
            raise RequestError(400, "ApiKey 认证须填写 API Key")

    return {
        "env": name,
        "url": url,
        "mode": mode,
        "index": index,
        "tier": tier,
        "aliases": aliases,
        "production": production,
        "disabled": disabled,
        "is_default": is_default,
        "auth_type": auth_type,
        "username": username,
        "password": password,
        "api_key": api_key,
        "branch": branch,
        "align": align,
        "verify_ssl": verify_ssl,
        "ca_cert": ca_cert,
        "proxy": proxy,
        "kibana_space": kibana_space,
        "kibana_api": kibana_api,
        "timeout": timeout,
        "max_size": max_size,
        "mask": mask,
        "auto_index": auto_index,
        "columns": columns,
        "follow_keys": follow_keys,
        "related": related,
        "indices": indices,
        "fields": fields,
        "service_map": service_map,
    }


def _to_list_item(norm):
    item = {
        "env": norm["env"],
        "url": norm["url"],
        "mode": norm["mode"],
        "index": norm["index"],
    }
    if norm["tier"]:
        item["tier"] = norm["tier"]
    if norm["aliases"]:
        item["aliases"] = norm["aliases"]
    if norm["production"]:
        item["production"] = True
    elif norm["tier"] == "prod":
        item["production"] = True
    if norm["disabled"]:
        item["disabled"] = True
    if norm["auth_type"] == "basic":
        item["username"] = norm["username"]
        if norm["password"]:
            item["password"] = norm["password"]
    elif norm["auth_type"] == "apikey":
        item["api_key"] = norm["api_key"]
    if norm["branch"]:
        item["branch"] = norm["branch"]
    if norm["align"]:
        item["align"] = norm["align"]
    if norm["verify_ssl"] is False:
        item["verify_ssl"] = False
    if norm["ca_cert"]:
        item["ca_cert"] = norm["ca_cert"]
    if norm["proxy"]:
        item["proxy"] = norm["proxy"]
    if norm["mode"] == "kibana":
        if norm["kibana_space"]:
            item["kibana_space"] = norm["kibana_space"]
        if norm["kibana_api"]:
            item["kibana_api"] = norm["kibana_api"]
    if norm["timeout"] is not None:
        item["timeout"] = norm["timeout"]
    if norm["max_size"] is not None:
        item["max_size"] = norm["max_size"]
    if norm["mask"] is not None:
        item["mask"] = norm["mask"]
    if norm["auto_index"] is not None:
        item["auto_index"] = norm["auto_index"]
    if norm["columns"]:
        item["columns"] = norm["columns"]
    if norm["follow_keys"]:
        item["follow_keys"] = norm["follow_keys"]
    if norm["related"] != "auto":
        item["related"] = norm["related"]
    if norm["indices"]:
        item["indices"] = norm["indices"]
    if norm["fields"]:
        item["fields"] = norm["fields"]
    if norm["service_map"]:
        item["service_map"] = norm["service_map"]
    return item


def _to_dict_item(norm):
    item = {
        "mode": norm["mode"],
        ("kibana_url" if norm["mode"] == "kibana" else "es_url"): norm["url"],
        "index": norm["index"],
        "verify_ssl": norm["verify_ssl"],
    }
    if norm["tier"]:
        item["tier"] = norm["tier"]
    if norm["aliases"]:
        item["aliases"] = norm["aliases"]
    if norm["production"]:
        item["production"] = True
    if norm["disabled"]:
        item["disabled"] = True
    if norm["auth_type"] == "basic":
        item["auth"] = {"type": "basic", "username": norm["username"], "password": norm["password"]}
    elif norm["auth_type"] == "apikey":
        item["auth"] = {"type": "apikey", "api_key": norm["api_key"]}
    else:
        item["auth"] = {"type": "none"}
    for k in ("branch", "align", "ca_cert", "proxy", "kibana_space", "kibana_api"):
        if norm[k]:
            item[k] = norm[k]
    for k in ("timeout", "max_size", "mask", "auto_index"):
        if norm[k] is not None:
            item[k] = norm[k]
    for k in ("columns", "follow_keys", "indices", "fields", "service_map"):
        if norm[k]:
            item[k] = norm[k]
    if norm["related"] != "auto":
        item["related"] = norm["related"]
    return item


def _check_alias_conflicts(cfg, name, aliases):
    for other_name, other_env in (cfg.get("environments") or {}).items():
        if other_name == name:
            continue
        if other_name in aliases or name in (other_env.get("aliases") or []):
            raise RequestError(409, "环境名或别名与已有环境 '%s' 冲突" % other_name)
        overlap = set(aliases) & set(other_env.get("aliases") or [])
        if overlap:
            raise RequestError(409, "别名 %s 与环境 '%s' 重复" % (", ".join(sorted(overlap)), other_name))


def _load_effective_safe():
    try:
        return core.load_config(include_disabled=True)
    except core.ElkError:
        return {"default_env": None, "fields": {}, "environments": {}}


def listing():
    info = _source_info()
    cfg = _load_effective_safe()
    raw_elk = _read_raw_elk(info["source"])
    raw_map = {}
    envs_raw = raw_elk.get("environments")
    if isinstance(envs_raw, list):
        for entry in envs_raw:
            if isinstance(entry, dict):
                ename = entry.get("env") or entry.get("name")
                if ename:
                    raw_map[ename] = entry
    elif isinstance(envs_raw, dict):
        raw_map = dict(envs_raw)

    default_env = cfg.get("default_env") or ""
    items = [
        _serialize_item(name, env, default_env, info["writable"], raw_map.get(name))
        for name, env in (cfg.get("environments") or {}).items()
    ]
    return dict(info, default_env=default_env, items=items)


def test_env(user, data):
    name = _clean_str(data.get("name") or data.get("env"), "环境名称", 64)
    if not name or not ENV_NAME_RE.fullmatch(name):
        raise RequestError(400, "环境名称须以字母或数字开头，仅允许字母、数字、- 和 _（1-64 位）")

    info = _source_info()
    cfg = _load_effective_safe()
    raw_elk = _read_raw_elk(info["source"])
    _, _, existing_raw = _find_raw_entry(raw_elk, name)
    existing_eff = (cfg.get("environments") or {}).get(name)

    norm = _normalize_payload(name, data, existing_raw=existing_raw, existing_effective=existing_eff, is_partial=False)
    _require_prod_perm(user, _effective_prod(name, norm["tier"], norm["production"]))

    probe_doc = {
        "default_env": name,
        "fields": cfg.get("fields") or {},
        "defaults": raw_elk.get("defaults") or {},
        "environments": [_to_list_item(dict(norm, disabled=False))],
    }
    probe_cfg = core._load_cfg_dict(probe_doc, "probe", include_disabled=True)
    probe_env = core.get_env(probe_cfg, name)
    started = time.monotonic()
    try:
        detail = core.op_ping(probe_env, interactive=False)
    except core.ElkError as exc:
        msg = diag._mask_text((str(exc).splitlines() or [type(exc).__name__])[0])[:300]
        raise RequestError(400, msg) from exc
    ms = max(1, int((time.monotonic() - started) * 1000))
    return {"ok": True, "ms": ms, "detail": diag._mask_text(detail)[:300]}


def create_env(user, data):
    actor = user["name"]
    name = _clean_str(data.get("name") or data.get("env"), "环境名称", 64)
    if not name or not ENV_NAME_RE.fullmatch(name):
        admin_audit.write_admin_audit(actor, "elk.env.create", name or "(invalid)", False,
                                      detail="环境名称格式无效", fail_closed=False)
        raise RequestError(400, "环境名称须以字母或数字开头，仅允许字母、数字、- 和 _（1-64 位）")

    with _LOCK:
        info = _source_info()
        if not info["writable"]:
            raise RequestError(409, info["reason"] or "当前 ELK 配置不可写")
        raw_elk = _read_raw_elk(info["source"])
        kind, _, existing_raw = _find_raw_entry(raw_elk, name)
        cfg = _load_effective_safe()
        if existing_raw is not None or name in (cfg.get("environments") or {}):
            admin_audit.write_admin_audit(actor, "elk.env.create", name, False,
                                          detail="环境已存在", fail_closed=False)
            raise RequestError(409, "环境 '%s' 已存在" % name)

        try:
            norm = _normalize_payload(name, data)
            _require_prod_perm(user, _effective_prod(name, norm["tier"], norm["production"]))
            _check_alias_conflicts(cfg, name, norm["aliases"])
        except RequestError as exc:
            admin_audit.write_admin_audit(actor, "elk.env.create", name, False,
                                          detail=str(exc), fail_closed=False)
            raise

        entry = _to_dict_item(norm) if kind == "dict" else _to_list_item(norm)
        envs = raw_elk.get("environments")
        if kind == "dict" and isinstance(envs, dict):
            envs[name] = entry
        else:
            if not isinstance(envs, list):
                envs = []
            envs.append(entry)
            raw_elk["environments"] = envs

        if norm["is_default"] or not raw_elk.get("default_env"):
            raw_elk["default_env"] = name
        if kind == "list" and norm["is_default"]:
            for row in raw_elk["environments"]:
                if isinstance(row, dict):
                    row.pop("default", None)

        admin_audit.write_admin_audit(
            actor,
            "elk.env.create",
            name,
            True,
            diff={"after": _mask_entry_for_audit(entry)},
            fail_closed=True,
        )
        _write_raw_elk(info["source"], raw_elk)
        admin_overview.SNAPSHOTS.invalidate("elk_connectivity")

    updated = listing()
    item = next((row for row in updated["items"] if row["name"] == name), None)
    return {"applied": True, "item": item, "default_env": updated["default_env"]}


def update_env(user, name, data):
    actor = user["name"]
    target = _clean_str(name, "环境名称", 64)
    if not target:
        raise RequestError(400, "缺少环境名称")

    with _LOCK:
        info = _source_info()
        if not info["writable"]:
            raise RequestError(409, info["reason"] or "当前 ELK 配置不可写")
        raw_elk = _read_raw_elk(info["source"])
        kind, locator, existing_raw = _find_raw_entry(raw_elk, target)
        cfg = _load_effective_safe()
        existing_eff = (cfg.get("environments") or {}).get(target)
        if existing_raw is None or existing_eff is None:
            admin_audit.write_admin_audit(actor, "elk.env.update", target, False,
                                          detail="环境不存在", fail_closed=False)
            raise RequestError(404, "环境 '%s' 不存在，请刷新列表" % target)

        was_prod = bool(existing_eff.get("production"))
        was_disabled = bool(existing_eff.get("disabled"))
        is_partial = "url" not in data
        action = "elk.env.update"
        if set(data.keys()) <= {"disabled"} and "disabled" in data:
            action = "elk.env.disable" if data["disabled"] else "elk.env.enable"

        try:
            _require_prod_perm(user, was_prod)
            norm = _normalize_payload(
                target,
                data,
                existing_raw=existing_raw,
                existing_effective=existing_eff,
                is_partial=is_partial,
            )
            _require_prod_perm(user, _effective_prod(target, norm["tier"], norm["production"]))
            _check_alias_conflicts(cfg, target, norm["aliases"])
        except RequestError as exc:
            admin_audit.write_admin_audit(actor, action, target, False,
                                          detail=str(exc), fail_closed=False)
            raise

        if was_disabled != norm["disabled"] and action == "elk.env.update":
            action = "elk.env.disable" if norm["disabled"] else "elk.env.enable"

        before_audit = _mask_entry_for_audit(existing_raw)
        entry = _to_dict_item(norm) if kind == "dict" else _to_list_item(norm)

        if kind == "dict":
            raw_elk["environments"][locator] = entry
        else:
            raw_elk["environments"][locator] = entry

        if "is_default" in data or "default" in data:
            if norm["is_default"]:
                raw_elk["default_env"] = target
                if kind == "list":
                    for row in raw_elk["environments"]:
                        if isinstance(row, dict):
                            row.pop("default", None)
            elif raw_elk.get("default_env") == target:
                # 取消默认时若仍有其他环境，切到首个其他启用环境
                others = [
                    (r.get("env") or r.get("name")) if kind == "list" else r
                    for r in (raw_elk["environments"] if kind == "list" else raw_elk["environments"].keys())
                ]
                others = [o for o in others if o and o != target]
                if others:
                    raw_elk["default_env"] = others[0]
                else:
                    raw_elk.pop("default_env", None)

        admin_audit.write_admin_audit(
            actor,
            action,
            target,
            True,
            diff={"before": before_audit, "after": _mask_entry_for_audit(entry)},
            fail_closed=True,
        )
        _write_raw_elk(info["source"], raw_elk)
        admin_overview.SNAPSHOTS.invalidate("elk_connectivity")

    updated = listing()
    item = next((row for row in updated["items"] if row["name"] == target), None)
    return {"applied": True, "item": item, "default_env": updated["default_env"]}


def delete_env(user, name):
    actor = user["name"]
    target = _clean_str(name, "环境名称", 64)
    if not target:
        raise RequestError(400, "缺少环境名称")

    with _LOCK:
        info = _source_info()
        if not info["writable"]:
            raise RequestError(409, info["reason"] or "当前 ELK 配置不可写")
        raw_elk = _read_raw_elk(info["source"])
        kind, locator, existing_raw = _find_raw_entry(raw_elk, target)
        cfg = _load_effective_safe()
        existing_eff = (cfg.get("environments") or {}).get(target)
        if existing_raw is None:
            admin_audit.write_admin_audit(actor, "elk.env.delete", target, False,
                                          detail="环境不存在", fail_closed=False)
            raise RequestError(404, "环境 '%s' 不存在，请刷新列表" % target)

        is_prod = bool((existing_eff or {}).get("production") or existing_raw.get("production"))
        try:
            _require_prod_perm(user, is_prod)
        except RequestError as exc:
            admin_audit.write_admin_audit(actor, "elk.env.delete", target, False,
                                          detail=str(exc), fail_closed=False)
            raise

        before_audit = _mask_entry_for_audit(existing_raw)
        if kind == "dict":
            raw_elk["environments"].pop(locator, None)
            remaining = list(raw_elk["environments"].keys())
        else:
            raw_elk["environments"].pop(locator)
            remaining = [
                (r.get("env") or r.get("name"))
                for r in raw_elk["environments"]
                if isinstance(r, dict) and (r.get("env") or r.get("name"))
            ]

        if raw_elk.get("default_env") == target:
            enabled_remaining = [
                n for n in remaining
                if not ((cfg.get("environments") or {}).get(n) or {}).get("disabled")
            ]
            if enabled_remaining:
                raw_elk["default_env"] = enabled_remaining[0]
            elif remaining:
                raw_elk["default_env"] = remaining[0]
            else:
                raw_elk.pop("default_env", None)

        admin_audit.write_admin_audit(
            actor,
            "elk.env.delete",
            target,
            True,
            diff={"before": before_audit},
            fail_closed=True,
        )
        _write_raw_elk(info["source"], raw_elk)
        admin_overview.SNAPSHOTS.invalidate("elk_connectivity")

    updated = listing()
    return {"name": target, "deleted": True, "default_env": updated["default_env"]}
