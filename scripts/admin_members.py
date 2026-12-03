"""成员配置编辑；所有文件写入和鉴权快照更新共用 Tokens.lock。"""
import hashlib
import hmac
import json
import os
import re
import secrets
import tempfile
import uuid
import shutil

import admin_audit
import admin_users
import admin_token_cipher
import unified_config


class RequestError(ValueError):
    def __init__(self, status, message):
        super().__init__(message)
        self.status = status


FLAGS = ("prod", "admin", "code", "disabled")


def rows(doc):
    return doc["tokens"] if isinstance(doc, dict) else doc


def _is_unified_tokens_path(path):
    ucfg = unified_config.config_path()
    return bool(ucfg and path and os.path.abspath(path) == ucfg)


def document(path):
    if _is_unified_tokens_path(path):
        return unified_config.get_tokens_doc()
    if path and os.path.isfile(path):
        with open(path, encoding="utf8") as f:
            return json.load(f)
    return []


def flags(row):
    return {key: row.get(key, key == "code") is True for key in FLAGS}


def digest(row):
    if row.get("sha256"):
        return row["sha256"]
    return hashlib.sha256(row["token"].encode()).hexdigest() if row.get("token") else ""


def member_version(record):
    state = [record["name"], digest(record), flags(record)]
    value = json.dumps(state, sort_keys=True).encode("utf-8")
    return hashlib.sha256(value).hexdigest()


def sources(http):
    store = http.TOKENS
    doc = document(store.path)
    configured = rows(json.loads(http.TOKENS_ENV)) if http.TOKENS_ENV else store.static or []
    return doc, [(r, "env") for r in configured] + [(r, "legacy") for r in rows(document(store.legacy))]


def ciphertext(doc, record, source):
    if source == "file":
        return record.get("encrypted_token")
    vault = doc.get("external_token_vault", {}) if isinstance(doc, dict) else {}
    return vault.get(digest(record).lower())


def listing(http):
    with http.TOKENS.lock:
        doc, other = sources(http)
        records = other + [(r, "file") for r in rows(doc)]
        items = [
            dict(
                flags(r),
                name=r["name"],
                source=source,
                fingerprint=digest(r)[:8],
                sha256=digest(r),
                recoverable=bool(ciphertext(doc, r, source)),
                version=member_version(r),
            )
            for r, source in records
        ]
    stats = admin_audit.query_call_logs(days=7, user_limit=None)
    by_name = {row["user"]: row for row in stats["by_user"]}
    for item in items:
        user = by_name.get(item["name"], {})
        item.update(calls=user.get("total", 0), last_seen=user.get("last_ts"))
    return {"items": items, "coverage": stats["coverage"]}


def edit(http, actor, bearer, method, name, data, current_user=None):
    action = {"POST": "token.create", "PATCH": "token.update", "DELETE": "token.delete",
              "REVEAL": "token.reveal", "BACKFILL": "token.backfill"}[method]
    credential_op = method in ("REVEAL", "BACKFILL")
    if method == "PATCH" and data.get("rotate") is True:
        action = "token.rotate"
    target = name if isinstance(name, str) else ""
    operation_id = uuid.uuid4().hex
    data = dict(data)
    version = data.pop("version", None)
    is_session = bool(current_user and current_user.get("auth_mode") == "session")
    try:
        with http.TOKENS.lock:
            store = http.TOKENS
            try:
                store._load()
            except FileNotFoundError:
                if not is_session:
                    raise
            if is_session:
                sys_user = admin_users.get_user(actor, http_mod=http)
                if not sys_user or sys_user.get("disabled"):
                    raise RequestError(403, "管理员凭据已变更")
                current = {
                    "name": sys_user["username"],
                    "admin": True,
                    "prod": bool(sys_user.get("prod")),
                    "code": bool(sys_user.get("code")),
                }
            else:
                fingerprint = http.sha256(bearer)
                current = next((r for r in store.items if hmac.compare_digest(r["sha256"], fingerprint)), None)
                if not current or current["name"] != actor or not current["admin"]:
                    raise RequestError(403, "管理员凭据已变更")
            doc, other = sources(http)
            members = rows(doc)
            if not target or target == "anonymous" or len(target) > 128 or any(ord(c) < 32 or c == "/" for c in target):
                raise RequestError(400, "成员名无效")
            allowed = set(FLAGS) | ({"name"} if method == "POST" else {"rotate", "snippet_only"} if method == "PATCH" else set())
            if credential_op:
                allowed = {"token"} if method == "BACKFILL" else set()
            if set(data) - allowed or any(type(v) is not bool for k, v in data.items() if k not in ("name", "token")):
                raise RequestError(400, "权限字段或类型无效")
            matches = [r for r in members if r["name"] == target]
            readonly = [r for r, _ in other if r["name"] == target]
            if readonly:
                if not ((credential_op or (method == "PATCH" and data.get("snippet_only"))) and len(readonly) == 1 and not matches):
                    raise RequestError(409, "环境变量及旧配置成员只读")
                # 只在副本上模拟替换，验证配置片段不会停用自己或移除最后一名管理员。
                proposed = dict(readonly[0])
                other = [(proposed if r is readonly[0] else r, source) for r, source in other]
                matches = [proposed]
            if (method == "POST" and matches) or len(matches) > 1:
                raise RequestError(409, "成员名称重复")
            if method != "POST" and not matches:
                raise RequestError(404, "成员不存在")
            record = matches[0] if matches else {"name": target}
            if (method == "PATCH" or credential_op) and version is None:
                raise RequestError(428, "请刷新成员列表后提交版本号")
            if version is not None and version != member_version(record):
                raise RequestError(409, "成员已变更，请刷新后重试")
            before = flags(record) if matches else None
            plain = None
            supplied = None
            if credential_op:
                if not is_session:
                    raise RequestError(403, "请使用管理员账号登录后操作")
                # An admin bearer can itself administer members, so require both scopes for it.
                if any((before[k] or before["admin"]) and not current[k] for k in ("prod", "code")):
                    raise RequestError(403, "无权访问该成员凭据")
                hashed = digest(record).lower()
                if sum(digest(r).lower() == hashed for r in members + [r for r, _ in other]) != 1:
                    raise RequestError(409, "成员凭据重复，请先处理重复配置")
                if method == "REVEAL":
                    sealed = ciphertext(doc, record, "external" if readonly else "file")
                    if not sealed:
                        raise RequestError(409, "请先补录原文")
                    secret = admin_token_cipher.decrypt(store.path, sealed)
                    if not hmac.compare_digest(http.sha256(secret), hashed):
                        raise RequestError(409, "保存的凭据与当前成员不匹配")
                    admin_audit.write_admin_audit(actor, action, target, True)
                    return {"token": secret}
                supplied = data.get("token")
                if not isinstance(supplied, str) or not hmac.compare_digest(http.sha256(supplied), hashed):
                    raise RequestError(400, "原文与当前 Token 不匹配")
            elif method == "DELETE":
                members.remove(record)
            else:
                if not matches:
                    members.append(record)
                record.update({key:data[key] for key in FLAGS if key in data})
                if method == "POST" or data.get("rotate"):
                    plain = "elk_" + secrets.token_urlsafe(32)
                    record.pop("token", None)
                    record["sha256"] = http.sha256(plain)
            if method != "DELETE":
                after = flags(record)
                if ((method == "POST" or data.get("prod") is True or data.get("rotate") is True)
                        and after["prod"] and not current["prod"]):
                    raise RequestError(403, "无权授予或轮换生产环境（prod）权限")
                if ((method == "POST" or data.get("code") is True or data.get("rotate") is True)
                        and after["code"] and not current["code"]):
                    raise RequestError(403, "无权授予或轮换源码（code）权限")
            if not is_session and target == actor and record.get("disabled"):
                raise RequestError(409, "不能停用自己")
            snapshot = http.token_items([r for r, _ in other] + members)
            seen = set()
            effective_admins = []
            for member in snapshot:
                fingerprint = member["sha256"]
                if fingerprint not in seen and re.fullmatch("[0-9a-f]{64}", fingerprint):
                    if member["admin"] and member["name"] != "anonymous":
                        effective_admins.append(member["name"])
                seen.add(fingerprint)
            if not effective_admins and not admin_users.has_active_admin(http_mod=http):
                raise RequestError(409, "必须保留有效管理员")
            diff = {"before": before, "after": None if method == "DELETE" else flags(record)}
            response = {"name": target}
            if plain:
                response["token"] = plain
            path = store.path
            parent = os.path.dirname(os.path.abspath(path)) if path else ""
            if data.get("snippet_only") or not path or not os.access(parent, os.W_OK) or (
                    os.path.exists(path) and not os.access(path, os.W_OK)):
                if method in ("DELETE", "BACKFILL"):
                    raise RequestError(409, "成员文件只读")
                response.update(applied=False, snippet=dict(flags(record), name=target, sha256=digest(record)))
                admin_audit.write_admin_audit(actor, action, target, True, detail="仅生成配置片段")
                return response
            if plain or method == "BACKFILL":
                has_existing = any(r.get("encrypted_token") for r in members) or (
                    isinstance(doc, dict) and doc.get("external_token_vault"))
                key = admin_token_cipher.cipher(path, initialize=not has_existing)
                sealed = key.encrypt((plain or supplied).encode("utf8")).decode("ascii")
                if readonly:
                    if not isinstance(doc, dict):
                        doc = {"tokens": members}
                    doc.setdefault("external_token_vault", {})[hashed] = sealed
                else:
                    record["encrypted_token"] = sealed
                    if method == "BACKFILL":
                        record["sha256"] = hashed
                        record.pop("token", None)
            if _is_unified_tokens_path(path):
                before_doc = unified_config.get_tokens_doc() if os.path.exists(path) else None
                admin_audit.write_admin_audit(actor, action, target, None, phase="accepted", operation_id=operation_id)
                unified_config.save_tokens_doc(doc)
                try:
                    admin_audit.write_admin_audit(actor, action, target, True, diff=diff,
                                                  phase="finished", operation_id=operation_id)
                except admin_audit.AuditWriteError:
                    if before_doc is not None:
                        unified_config.save_tokens_doc(before_doc)
                    raise
                store.items, store._stat_key = snapshot, None
                return dict(response, applied=True)
            fd, tmp = tempfile.mkstemp(dir=parent)
            try:
                with os.fdopen(fd, "w", encoding="utf8") as f:
                    json.dump(doc, f, ensure_ascii=False, indent=2)
                    f.flush()
                    os.fsync(f.fileno())
                admin_audit.write_admin_audit(actor, action, target, None, phase="accepted", operation_id=operation_id)
                backup = None
                try:
                    if os.path.exists(path):
                        with tempfile.NamedTemporaryFile(dir=parent, delete=False) as old:
                            backup = old.name
                            with open(path, "rb") as original:
                                shutil.copyfileobj(original, old)
                            old.flush()
                            os.fsync(old.fileno())
                    os.replace(tmp, path)
                    try:
                        admin_audit.write_admin_audit(actor, action, target, True, diff=diff,
                                                     phase="finished", operation_id=operation_id)
                    except admin_audit.AuditWriteError:
                        if backup:
                            os.replace(backup, path)
                            backup = None
                        else:
                            os.unlink(path)
                        raise
                    store.items, store._stat_key = snapshot, None
                finally:
                    if backup and os.path.exists(backup):
                        os.unlink(backup)
            finally:
                if os.path.exists(tmp):
                    os.unlink(tmp)
            return dict(response, applied=True)
    except (RequestError, OSError, ValueError, admin_audit.AuditWriteError) as exc:
        admin_audit.write_admin_audit(actor, action, target, False, detail=str(exc), operation_id=operation_id, phase="finished", fail_closed=False)
        raise
