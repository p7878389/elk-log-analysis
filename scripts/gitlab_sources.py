"""管理员配置的 GitLab 来源。凭据仅存入服务私有数据目录。"""
import hashlib
import json
import os
from pathlib import Path
import re
import tempfile
from urllib.parse import urlsplit
import uuid

import code_core as code
import repo_sync
import unified_config


def _path():
    return Path(code.load_code_config()["cache"]) / "gitlab-sources.json"


def _rows():
    if unified_config.is_enabled():
        rows = unified_config.get_gitlab_sources()
        if rows or unified_config.exists():
            return rows
    try:
        return json.loads(_path().read_text(encoding="utf-8"))
    except FileNotFoundError:
        return []


def _public(row):
    return {k: row[k] for k in ("id", "name", "url", "groups")}


def _entry(data, rows):
    key = data.get("id")
    old = next((r for r in rows if r["id"] == key), {})
    if key and not old:
        raise ValueError("来源不存在，请刷新列表")
    fields = {}
    for k in ("name", "url", "groups", "token"):
        v = data.get(k, "")
        if not isinstance(v, str) or len(v) > 2048 or any(ord(c) < 32 for c in v):
            raise ValueError("配置格式无效")
        fields[k] = v.strip()
    url = fields["url"] = fields["url"].rstrip("/")
    parsed = urlsplit(url)
    if (parsed.scheme != "https" or not parsed.hostname or parsed.username is not None
            or parsed.query or parsed.fragment or "\\" in url or " " in url
            or any(part in (".", "..") for part in parsed.path.split("/"))):
        raise ValueError("请输入 HTTPS GitLab 实例地址，可包含部署子路径")
    if not fields["name"] or len(fields["name"]) > 80:
        raise ValueError("来源名称须为 1 到 80 个字符")
    groups = [g.strip() for g in fields["groups"].split(",") if g.strip()]
    if any(not all(re.fullmatch(r"[\w.-]+", p) and p not in (".","..") for p in g.split("/")) for g in groups):
        raise ValueError("组路径格式无效，多个组请用逗号分隔")
    fields["groups"] = ",".join(dict.fromkeys(groups))
    if not fields["token"] and old.get("url") == url:
        fields["token"] = old["token"]
    if not fields["token"]:
        raise ValueError("新增来源或修改地址时须填写访问令牌")
    return dict(fields, id=key or uuid.uuid4().hex)


def save(data):
    with code._Lock(code.load_code_config(), "gitlab-sources"):
        rows = _rows()
        row = _entry(data, rows)
        rows = [old for old in rows if old["id"] != row["id"]] + [row]
        _store(rows)
    return _public(row)


def remove(key):
    with code._Lock(code.load_code_config(), "gitlab-sources"):
        rows = _rows()
        retained = [row for row in rows if row["id"] != key]
        if len(rows) == len(retained):
            raise ValueError("来源不存在，请刷新列表")
        _store(retained)


def _store(rows):
    if unified_config.is_enabled():
        unified_config.save_gitlab_sources(rows)
        return
    path = _path()
    with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=path.parent, delete=False) as f:
        try:
            json.dump(rows, f, ensure_ascii=False)
            f.flush()
            os.fsync(f.fileno())
            f.close()
            os.replace(f.name, path)
        finally:
            Path(f.name).unlink(missing_ok=True)


def _config(row):
    env = {k:v for k,v in os.environ.items() if not k.startswith("ELK_GITLAB_")}
    env.update(ELK_GITLAB_URL=row["url"], ELK_GITLAB_GROUPS=row["groups"],
               ELK_GITLAB_TOKEN=row["token"], ELK_GITLAB_AUTH="token", ELK_GITLAB_GIT_PROTOCOL="https")
    if os.environ.get("ELK_GITLAB_CA_CERT"):
        env["ELK_GITLAB_CA_CERT"] = os.environ["ELK_GITLAB_CA_CERT"]
    cfg = repo_sync.load_sync_config(env)
    namespace = row["id"] + "-" + hashlib.sha256(row["url"].encode()).hexdigest()[:12]
    cfg["source"] = namespace
    if cfg["dir"]:
        cfg["dir"] = os.path.join(cfg["dir"], ".gitlab-sources", namespace)
    return cfg


def config(key):
    for row in _rows():
        if row["id"] == key:
            return _config(row)
    raise ValueError("来源不存在")


def configs():
    return [_config(row) for row in _rows()]


def listing():
    items = []
    for row in _rows():
        status = repo_sync.read_status(_config(row)) or {}
        failed = bool(status.get("error") or status.get("failed") or status.get("index_failed"))
        state = "同步中" if status.get("running") else "失败" if failed else "成功" if status else "尚未同步"
        items.append(dict(_public(row), state=state, finished=status.get("finished")))
    return items


def preview(data):
    cfg = _config(_entry(data, _rows()))
    repo_sync.check_login(cfg)
    projects = repo_sync.list_projects(cfg)
    return {"total": len(projects), "projects": [p["path_with_namespace"] for p in projects[:10]]}
