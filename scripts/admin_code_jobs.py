"""提交及观察代码任务。临时凭据仅由后台闭包持有。"""
import json
import os
import re
import time
import urllib.parse
import uuid

import gitnexus_index_runner as runner

import admin_tasks
import admin_workbench as wb
import code_core as code
import elk_core as core
from admin_members import RequestError
from admin_storage import directory_version


def option_types(data, allowed):
    if set(data) - set(allowed) or any(type(v) is not allowed[k] for k,v in data.items()):
        raise RequestError(400,"任务参数类型或名称无效")


def ref_options(data):
    if "commit" in data and not re.fullmatch(r"[0-9a-fA-F]{7,64}",data["commit"]):
        raise RequestError(400,"commit 必须是提交哈希")
    if "branch" in data and (not data["branch"] or data["branch"].startswith("-") or
                            not re.fullmatch(r"[A-Za-z0-9_./-]+", data["branch"]) or ".." in data["branch"]):
        raise RequestError(400,"分支名无效")


def checkpoint(cfg, path, name, commit, pid):
    return {"cache":cfg["cache"],"worktree":path,"name":name,"commit":commit,"pid":pid}


def observe(job):
    cfg = {"cache":job["cache"]}
    max_wait = runner.index_timeout(job) + 120
    deadline = time.monotonic() + max_wait
    if job.get("run_id"):
        metadata = runner.run_path(cfg["cache"], job["run_id"], ".json")
        while True:
            with code._Lock(cfg, "wt-" + job["name"]):
                if not os.path.isfile(metadata):
                    raise RuntimeError("服务在构建派发前中断")
                state = runner.read_json(metadata)
                if state["run_id"] != job["run_id"] or state["commit"] != job["commit"]:
                    raise RuntimeError("构建记录不匹配")
                if state["status"] == "success":
                    return {"name":job["name"], "commit":job["commit"], "log":"index/runs/"+job["run_id"]+".log"}
                if not code.index_job_active(state):
                    raise RuntimeError("索引未完成，请查看本次构建日志")
            if time.monotonic() >= deadline:
                raise RuntimeError("索引观察超时（%ds），请查看本次构建日志" % max_wait)
            time.sleep(.25)
    # 只认本次提交对应的构建记录。日志文件名会在下一次构建时复用。
    while True:
        with code._Lock(cfg,"wt-"+job["name"]):
            with open(code._index_file(cfg,job["name"]),encoding="utf-8") as f:
                run = json.load(f)
            if run.get("pid") != job["pid"] or run.get("commit") != job["commit"]:
                raise RuntimeError("索引任务记录已变更")
            if not code._alive(run["pid"]):
                state = code.index_state(cfg,job["worktree"],job["name"])
                if state["indexed_commit"] != job["commit"] or not code._log_succeeded(run["log"],run.get("start_offset",0)):
                    raise RuntimeError("索引未成功完成，请查看索引日志")
                return {"name":job["name"],"commit":job["commit"],"log":"index/"+job["name"]+".log"}
        if time.monotonic() >= deadline:
            raise RuntimeError("索引观察超时（%ds），请查看索引日志" % max_wait)
        time.sleep(1)


def build_index(cfg, name, save, commit=None, version=None, force=False):
    root = os.path.realpath(code._cache_dir(cfg, "worktrees"))
    wt = os.path.join(root, name)
    with code._Lock(cfg, "wt-" + name):
        if os.path.realpath(wt) != wt or not os.path.isfile(os.path.join(wt, ".git")):
            raise RequestError(409, "工作树不可用")
        if version and version != directory_version(os.lstat(wt)):
            raise RequestError(409, "工作树已变更，请刷新")
        actual = code.git(wt, "rev-parse", "HEAD").strip()
        if commit and commit != actual:
            raise RequestError(409, "工作树提交已变更，请重新定位")
        state = code.index_state(cfg, wt, name)
        if state["state"] == "unknown":
            raise RequestError(409, "索引状态文件异常，请稍后重试")
        if state["state"] == "fresh" and not force:
            return {"name":name, "commit":actual}
        if state["state"] == "building":
            try:
                with open(code._index_file(cfg, name), encoding="utf-8") as f:
                    existing = json.load(f)
            except (OSError, ValueError):
                raise RequestError(409, "索引状态文件异常，请稍后重试")
            if not isinstance(existing, dict) or existing.get("commit") != actual:
                raise RequestError(409, "正在构建其他提交")
            if force and not existing.get("force"):
                raise RequestError(409, "该工作树正在进行普通索引构建，请等待完成后再强制重建")
            job = checkpoint(cfg, wt, name, actual, existing.get("pid"))
            if existing.get("run_id"):
                job["run_id"] = existing["run_id"]
            if existing.get("timeout"):
                job["timeout"] = existing["timeout"]
            save(job)
        else:
            job = dict(checkpoint(cfg, wt, name, actual, None), run_id=uuid.uuid4().hex,
                       deadline=time.time()+60, timeout=runner.index_timeout())
            save(job)
            runner.launch(cfg, job, force)
    return observe(job)


def submit(http,user,path,data):
    if not user["code"]:
        raise RequestError(403,"需要源码权限")
    wb.authorize(http,user,"code_prepare",{})
    cfg = code.load_code_config()
    if path == "/storage/index":
        option_types(data,{"name":str,"version":str,"commit":str})
        ref_options(data)
        name = data.get("name","")
        if not name or name in (".","..") or any(c in name for c in "/\\:\0") or ".stale-" in name:
            raise RequestError(400,"工作树名称无效")
        def rebuild(save):
            return build_index(cfg, name, save, data.get("commit"), data.get("version"), force=True)
        return admin_tasks.submit("index",data,user["name"],rebuild)

    options = {"env":str,"repo":str,"branch":str,"commit":str,"index":bool,"refresh":bool,"confirm_production":bool}
    cloning = path == "/repos/clone"
    if cloning:
        options.update(git_url=str,access_token=str)
    option_types(data,options)
    ref_options(data)
    env = wb.environment(user,data)
    target = {k:v for k,v in data.items() if k!="access_token"}
    target.update(env=env["_name"],index=data.get("index",True))
    secret = data.get("access_token")
    if cloning:
        if not secret or not secret.isascii() or not secret.strip() or any(ord(c)<32 for c in secret):
            raise RequestError(400,"需要有效的临时凭据")
        url = urllib.parse.urlsplit(data.get("git_url",""))
        base = urllib.parse.urlsplit(os.environ.get("ELK_GITLAB_URL",""))
        if (not url.hostname or (url.scheme,url.netloc) != (base.scheme,base.netloc) or
                url.scheme not in ("https","http") or url.username or url.password or url.query or url.fragment
                or not re.fullmatch(r"/[A-Za-z0-9_./-]+",url.path) or ".." in url.path or secret in json.dumps(target)):
            raise RequestError(400,"请使用已配置 GitLab 的无凭据仓库地址")
        name = re.sub(r"\.git$","",os.path.basename(url.path))
        if not re.fullmatch(r"[A-Za-z0-9_.-]+", name) or name in (".",".."):
            raise RequestError(400,"仓库名无效")
        target["repo"] = name
    else:
        if not data.get("repo"):
            raise RequestError(400,"需要仓库名")
        wb.local_target(cfg,data)

    def prepare(save):
        if cloning:
            try:
                with code._Lock(cfg,"repo-"+target["repo"]):
                    local = os.path.join(cfg["roots"][0],target["repo"]) if cfg["roots"] else None
                    if local and not os.path.lexists(local):
                        save({"stage":"cloning", "local":os.path.abspath(local), "repo":target["repo"]})
                    code.clone_manual(cfg,target["git_url"],secret,target["repo"],target.get("branch"))
            except Exception:
                raise RuntimeError("仓库克隆失败，请核对仓库地址和凭据") from None
        if cloning:
            save({"stage":"cloned", "repo":target["repo"]})
        scoped = code.scoped(cfg,env)
        info = code.resolve_service(scoped,repo=target["repo"])
        ctx = code.resolve_commit(scoped,env,target,info,core.parse_tz(None),False)
        _,name,_,notes,actual = code.ensure_worktree(
            scoped,info,ctx,want_index=False,exact=bool(target.get("commit")),
            refresh=bool(target.get("refresh")),touch=False)
        sha = ctx["commit"]["sha"]
        if actual != sha:
            hint = "；".join(notes) if notes else "工作树提交已变化，请重新准备"
            raise RuntimeError("工作树未切换到目标提交 %s（当前 %s）：%s" % (sha[:10], actual[:10], hint))
        code._touch_lease(scoped, name)
        if not target["index"]:
            return {"name":name,"commit":actual}
        return build_index(cfg, name, save, actual)
    return admin_tasks.submit("clone" if cloning else "prepare",target,user["name"],prepare)
