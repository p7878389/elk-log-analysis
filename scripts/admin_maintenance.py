"""第二批维护接口。由管理路由完成身份和同源检查后调用。"""
import json
import sqlite3
import subprocess
import time
import urllib.parse

import admin_code_jobs
import admin_elk
import admin_workbench
import admin_audit
import admin_gc
import admin_members
import admin_tasks
import diag
import elk_core as core
import repo_sync
import gitlab_sources
from admin_members import RequestError


def client_configs(url):
    http = {"type": "http", "url": url, "headers": {"Authorization": "Bearer ${ELK_MCP_TOKEN}"}}
    gemini = {"httpUrl": url, "headers": {"Authorization": "Bearer ${ELK_MCP_TOKEN}"}}
    antigravity = {"url": url, "headers": {"Authorization": "Bearer ${ELK_MCP_TOKEN}"}}
    cursor = {"url": url, "headers": {"Authorization": "Bearer ${env:ELK_MCP_TOKEN}"}}
    return {
        "Claude Code": json.dumps({"mcpServers": {"elk": http}}, indent=2),
        "Codex": '[mcp_servers.elk]\nurl = %s\nbearer_token_env_var = "ELK_MCP_TOKEN"' % json.dumps(url),
        "Gemini CLI": json.dumps({"mcpServers": {"elk": gemini}}, indent=2),
        "Antigravity": json.dumps({"mcpServers": {"elk": antigravity}}, indent=2),
        "CC Switch": json.dumps(http, indent=2),
        "Cursor": json.dumps({"mcpServers": {"elk": cursor}}, indent=2),
    }


def sync_repositories(source_id=None):
    if source_id is not None:
        return _sync_config(gitlab_sources.config(source_id))
    configs = repo_sync.configured_sources()
    if not configs:
        raise RequestError(409, "请在系统设置中添加 GitLab 来源")
    if len(configs) == 1:
        return _sync_config(configs[0])
    total = {"total": 0, "updated": 0, "failed": []}
    for config in configs:
        try:
            result = _sync_config(config)
            total["total"] += result["total"]
            total["updated"] += result["updated"]
            total["failed"].extend(result["failed"])
        except (OSError, core.ElkError, RuntimeError) as exc:
            total["failed"].append({"repo": config["url"], "error": str(exc)})
    return total


def _sync_config(config):
    # 定时任务使用同一把锁；若它已开始，等待并复用其落盘结果。
    try:
        result = repo_sync.run_sync(config)
    except Exception as exc:
        if str(exc) != "同步正在进行中":
            raise
        with repo_sync._RUN_LOCK:
            result = repo_sync.read_status(config)
    if not result or result.get("error"):
        raise RuntimeError("同步失败，请查看 sync.log")
    return {
        "started": result.get("started"), "total": result.get("total"), "updated": result.get("updated"),
        "failed": [{"repo": row["repo"], "error": diag._mask_text(row.get("error", ""))}
                   for row in result.get("failed", []) + result.get("index_failed", [])],
    }


def dispatch(http, user, bearer, method, path, body):
    actor = user["name"]
    try:
        data = json.loads(body) if body else {}
        if not isinstance(data, dict):
            raise RequestError(400, "请求体必须是 JSON 对象")
        if path in ("/code/prepare","/repos/clone","/storage/index") and method == "POST":
            return 202, admin_code_jobs.submit(http,user,path,data)
        if path == "/tool" and method == "POST":
            return 200, admin_workbench.invoke(http,user,data)
        if path == "/tokens" and method == "GET":
            return 200, admin_members.listing(http)
        if path == "/tokens" and method == "POST":
            return 200, admin_members.edit(http, actor, bearer, method, data.get("name"), data, current_user=user)
        if path.startswith("/tokens/") and method == "POST":
            target, _, operation = path[8:].rpartition("/")
            if operation in ("reveal", "backfill") and target:
                return 200, admin_members.edit(http, actor, bearer, operation.upper(),
                                               urllib.parse.unquote(target), data, current_user=user)
        if path.startswith("/tokens/") and method in ("PATCH","DELETE"):
            return 200, admin_members.edit(http, actor, bearer, method, urllib.parse.unquote(path[8:]), data, current_user=user)
        if path == "/tasks" and method == "GET":
            return 200, admin_tasks.lookup()
        if path.startswith("/tasks/") and method == "GET":
            task = admin_tasks.lookup(path[7:])
            if not task or not path[7:]:
                raise RequestError(404, "任务不存在")
            return 200, task
        if path == "/storage/worktree" and method == "DELETE":
            return 200, admin_gc.remove_one(actor, data)
        if path == "/storage/gc" and method == "POST":
            if data.get("dry_run") is True:
                return 200, admin_gc.preview(actor,data)
            target, run = admin_gc.confirmed(actor,data)
            return 202, admin_tasks.submit("gc",target,actor,run)
        if path == "/elk/envs" and method == "GET":
            return 200, admin_elk.listing()
        if path == "/elk/envs" and method == "POST":
            return 200, admin_elk.create_env(user, data)
        if path == "/elk/envs/test" and method == "POST":
            return 200, admin_elk.test_env(user, data)
        if path.startswith("/elk/envs/") and method == "PATCH":
            return 200, admin_elk.update_env(user, urllib.parse.unquote(path[10:]), data)
        if path.startswith("/elk/envs/") and method == "DELETE":
            return 200, admin_elk.delete_env(user, urllib.parse.unquote(path[10:]))
        if path in ("/gitlab/sources", "/gitlab/sources/test"):
            if not user.get("code") or "code_repos" in http.DISABLED:
                raise RequestError(403, "当前账号或服务未启用源码权限")
            if path == "/gitlab/sources" and method == "GET":
                legacy = repo_sync.load_sync_config()
                return 200, {"items": gitlab_sources.listing(), "environment": legacy["url"] if legacy else ""}
            if path == "/gitlab/sources" and method == "DELETE":
                admin_audit.write_admin_audit(actor, "gitlab.source.remove", "GitLab", None, phase="accepted")
                try:
                    gitlab_sources.remove(data.get("id"))
                except ValueError as exc:
                    raise RequestError(404, str(exc)) from exc
                return 200, {"ok": True}
            if method == "POST":
                try:
                    if path.endswith("/test"):
                        return 200, gitlab_sources.preview(data)
                    admin_audit.write_admin_audit(actor, "gitlab.source.save", "GitLab", None, phase="accepted")
                    return 200, gitlab_sources.save(data)
                except (ValueError, core.ElkError) as exc:
                    raise RequestError(400, str(exc)) from exc
        if path == "/repos/sync" and method == "POST":
            if not user.get("code"):
                raise RequestError(403, "需要源码权限")
            if "code_repos" in http.DISABLED:
                raise RequestError(403, "工具 code_repos 已在服务端禁用")
            source_id = data.get("source_id")
            if source_id is None:
                return 202, admin_tasks.submit("repo_sync",{},actor,sync_repositories)
            if not isinstance(source_id, str) or not any(row["id"] == source_id for row in gitlab_sources.listing()):
                raise RequestError(404, "来源不存在")
            return 202, admin_tasks.submit("repo_sync", {"source_id": source_id}, actor,
                                           lambda: sync_repositories(source_id))
        if path == "/doctor" and method == "POST":
            if "elk_doctor" in http.DISABLED:
                raise RequestError(403, "工具 elk_doctor 已在服务端禁用")
            allowed = {"connectivity", "fix", "confirm_production", "days"}
            if set(data) - allowed or any(type(v) is not bool for k,v in data.items() if k != "days"):
                raise RequestError(400,"诊断参数无效")
            days = data.get("days",7)
            if type(days) is not int or days not in (1,7,30):
                raise RequestError(400,"诊断窗口须为 1、7 或 30 天")
            opts = dict(connectivity=data.get("connectivity",True), fix=data.get("fix",False),
                        confirm_production=data.get("confirm_production",False), days=days)
            if opts["confirm_production"] and not user["prod"]:
                raise RequestError(403,"需要生产环境权限")
            def report():
                started = time.monotonic()
                result = diag.run_doctor(**opts, structured=True)
                return dict(result, elapsed_ms=round((time.monotonic()-started)*1000))
            return 202, admin_tasks.submit("doctor",opts,actor,report)
        raise RequestError(405,"不支持该操作")
    except RequestError as exc:
        warning = None
        if method != "GET" and path != "/tool" and not path.startswith(("/tokens", "/elk/envs")) and path != "/storage/worktree":
            warning = admin_audit.write_admin_audit(actor,path,path,False,str(exc),fail_closed=False)
        return exc.status, {"error":str(exc), "audit_warning":warning}
    except admin_audit.AuditWriteError:
        return 503, {"error":"无法写入管理审计，操作已拒绝"}
    except (json.JSONDecodeError, UnicodeError):
        return 400, {"error":"无效 JSON"}
    except (OSError, sqlite3.Error, core.ElkError, ValueError, KeyError, TypeError, subprocess.SubprocessError):
        return 503, {"error":"维护数据无法读取或保存"}
