"""GitLab 仓库同步：列出令牌有权限的全部项目，部分 clone / fetch 到代码目录，可选预建 GitNexus 索引。
供 mcp_http.py（定时）、mcp_server.py（code_repos 工具）、elk.py（repo-sync 命令）共用，仅标准库。

环境变量：
  ELK_GITLAB_URL            GitLab 地址，如 https://gitlab.example.com（支持自建实例）
  认证（访问令牌 / OAuth 令牌 / 账号密码）与拉取协议（HTTPS / SSH）见 gitlab_auth.py
  ELK_GITLAB_GROUPS         只同步这些组（完整路径，逗号分隔，含子组）；不设则同步令牌所属账号是成员的全部项目
  ELK_GITLAB_EXCLUDE        排除的项目，按 path_with_namespace 通配，逗号分隔，如 sandbox/*,*/docs
  ELK_REPO_SYNC_DIR         clone 到哪个目录，默认 ELK_CODE_ROOT 的第一个目录
  ELK_REPO_SYNC_INTERVAL    HTTP 服务内定时同步的间隔秒数，默认 21600（6 小时）；0 关闭定时
  ELK_REPO_SYNC_JOBS        并发 clone/fetch 数，默认 4
  ELK_REPO_SYNC_INDEX       同步后为哪些环境的分支预建 GitNexus 索引，如 prod 或 test,prod；默认不预建
  ELK_REPO_SYNC_INDEX_REPOS 只为这些仓库预建索引（仓库名通配，逗号分隔），默认全部
  ELK_REPO_SYNC_INDEX_TIMEOUT 单个仓库建索引的超时秒数，默认 3600

安全约束：只 clone 令牌可见且未被排除的项目；本脚本 clone 的仓库（登记在清单中）会被强制对齐到远程默认分支，
清单外已有的仓库只 fetch、不改工作区；GitLab 上已无权限/已删除的项目只标记为 stale，不自动删除。
"""
import fnmatch
import json
import os
import re
import subprocess
import tempfile
import threading
import time
import urllib.parse
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime

import code_core as code
import elk_core as core
import gitlab_auth
import unified_config

MANIFEST = ".elk-repo-sync.json"
_RUN_LOCK = threading.Lock()  # 进程内：定时任务与手动触发不重叠
_TRIGGER = threading.Event()


def _split(v):
    if isinstance(v, list):
        return [str(x).strip() for x in v if str(x).strip()]
    return [x.strip() for x in (v or "").split(",") if x.strip()]


def _sync_interval(environ):
    raw = environ.get("ELK_REPO_SYNC_INTERVAL")
    if raw in (None, ""):
        raw = unified_config.get_gitlab_section(environ).get("interval")
    return 21600 if raw in (None, "") else int(raw)


def load_sync_config(environ=None):
    """返回同步配置；未配置 GitLab 时返回 None。"""
    environ = os.environ if environ is None else environ
    auth = gitlab_auth.load(environ)
    if auth is None:
        return None
    ccfg = code.load_code_config(environ)
    ugit = unified_config.get_gitlab_section(environ) if auth.get("source") == "config.json" else {}
    return {
        "url": auth["url"],
        "auth": auth,
        "groups": _split(environ.get("ELK_GITLAB_GROUPS") if environ.get("ELK_GITLAB_GROUPS") is not None else ugit.get("groups")),
        "exclude": _split(environ.get("ELK_GITLAB_EXCLUDE") if environ.get("ELK_GITLAB_EXCLUDE") is not None else ugit.get("exclude")),
        "dir": ccfg["sync_dir"],
        "interval": _sync_interval(environ),
        "jobs": max(1, int(environ.get("ELK_REPO_SYNC_JOBS") or ugit.get("jobs") or 4)),
        "index_envs": _split(environ.get("ELK_REPO_SYNC_INDEX") if environ.get("ELK_REPO_SYNC_INDEX") is not None else ugit.get("index_envs")),
        "index_repos": _split(environ.get("ELK_REPO_SYNC_INDEX_REPOS") if environ.get("ELK_REPO_SYNC_INDEX_REPOS") is not None else ugit.get("index_repos")),
        "index_timeout": int(environ.get("ELK_REPO_SYNC_INDEX_TIMEOUT") or ugit.get("index_timeout") or 3600),
        "code": ccfg,
    }


def _state_dir(scfg):
    return code._cache_dir(scfg["code"], "repo-sync", scfg.get("source", ""))


def status_path(scfg):
    return os.path.join(_state_dir(scfg), "status.json")


def _log(scfg, msg):
    line = "[%s] %s" % (datetime.now().strftime("%Y-%m-%d %H:%M:%S"), msg)
    try:
        with open(os.path.join(_state_dir(scfg), "sync.log"), "a", encoding="utf-8") as f:
            f.write(line + "\n")
    except OSError:
        pass
    return line


# ---------------------------------------------------------------- GitLab API

def _api(scfg, path, params=None):
    return gitlab_auth.api(scfg["auth"], path, params)


def _paged(scfg, path, params):
    page, out = "1", []
    while page:
        data, page = _api(scfg, path, dict(params, page=page, per_page=100))
        out.extend(data)
    return out


def check_login(scfg):
    """确定并验证 API 凭据（auto 时从 git 凭据管理器检测），返回 GitLab 用户名。"""
    bad = gitlab_auth.problem(scfg["auth"])
    if bad:
        raise core.ElkError(bad)
    return gitlab_auth.resolve_api(scfg["auth"])


def check_all(scfg):
    """repo-sync --check：API 凭据 + SSH、HTTPS 两种拉取方式都实测一遍，报告各自结果与将采用的方式。"""
    auth = scfg["auth"]
    lines = ["GitLab: %s" % scfg["url"]]
    try:
        user = check_login(scfg)
    except core.ElkError as e:
        return "\n".join(lines + ["✘ API：%s" % e])
    lines.append("✔ API：以 %s 登录（%s）" % (user, gitlab_auth.describe(auth).split("；")[0][4:]))
    lines += ["  · " + d for d in auth["detect"]]
    data, _ = _api(scfg, "/groups/%s/projects" % urllib.parse.quote(scfg["groups"][0], safe="")
                   if scfg["groups"] else "/projects",
                   {"membership": "true", "archived": "false", "per_page": 1, "include_subgroups": "true"})
    if not data:
        return "\n".join(lines + ["· 账号下没有可见项目，无法测试拉取"])
    p = data[0]
    lines.append("用项目 %s 测试拉取：" % p.get("path_with_namespace"))
    results = gitlab_auth.probe_transports(auth, p.get("http_url_to_repo"), p.get("ssh_url_to_repo"),
                                           stop_on_success=False) if auth["protocol"] == "auto" else \
        gitlab_auth.probe_transports(auth, p.get("http_url_to_repo"), p.get("ssh_url_to_repo"))
    for proto, ok, why in results:
        lines.append("  %s %s%s" % ("✔" if ok else "✘", proto.upper(), "" if ok else "：%s" % why))
    chosen = next((proto for proto, ok, _ in results if ok), None)
    lines.append("→ 同步时将使用 %s 拉取代码" % chosen.upper() if chosen else "✘ 两种方式都无法拉取代码")
    return "\n".join(lines)


def choose_transport(scfg, projects):
    """确定拉代码的协议（auto：SSH 优先，不通用 HTTPS），并给每个项目填上 clone 地址。
    以前几个项目实测，避免某一个项目的权限特例导致误判。"""
    auth, last = scfg["auth"], None
    for p in projects[:3]:
        try:
            gitlab_auth.resolve_transport(auth, p["http_url"], p["ssh_url"])
            break
        except core.ElkError as e:
            last = e
    else:
        if projects:
            raise last
    for p in projects:
        p["url"] = gitlab_auth.clone_url(auth, p)
    return projects


def list_projects(scfg, search=None):
    """令牌可见的项目（排除归档、空仓库、仓库功能关闭的项目，以及 ELK_GITLAB_EXCLUDE 命中的项目）。
    search 只取名称/路径包含该关键字的项目（GitLab 服务端过滤），供按需 clone 使用。"""
    base = {"archived": "false", "order_by": "id", "sort": "asc"}
    if search:
        base["search"] = search
    if scfg["groups"]:
        raw = []
        for g in scfg["groups"]:
            raw.extend(_paged(scfg, "/groups/%s/projects" % urllib.parse.quote(g, safe=""),
                              dict(base, include_subgroups="true", with_shared="false")))
    else:
        raw = _paged(scfg, "/projects", dict(base, membership="true"))
    seen, out = set(), []
    for p in raw:
        pwn = p.get("path_with_namespace", "")
        if p["id"] in seen or p.get("empty_repo") or p.get("archived") \
                or p.get("repository_access_level") == "disabled" \
                or any(fnmatch.fnmatch(pwn, pat) for pat in scfg["exclude"]):
            continue
        seen.add(p["id"])
        out.append({"id": p["id"], "path": p["path"], "path_with_namespace": pwn,
                    "http_url": p.get("http_url_to_repo") or "", "ssh_url": p.get("ssh_url_to_repo") or "",
                    "default_branch": p.get("default_branch") or ""})
    return out


# ---------------------------------------------------------------- 本地目录

def _load_manifest(scfg):
    try:
        with open(os.path.join(scfg["dir"], MANIFEST), encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return {"projects": {}}


def _save_manifest(scfg, m):
    path = os.path.join(scfg["dir"], MANIFEST)
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(m, f, ensure_ascii=False, indent=1)
    os.replace(tmp, path)


def _norm_url(u):
    """http(s)/ssh 两种 remote 写法归一为 host/path，用于判断已有目录是否就是该项目。"""
    u = (u or "").strip().lower()
    if u.startswith("git@"):
        u = u[4:].replace(":", "/", 1)
    else:
        u = urllib.parse.urlsplit(u)
        u = (u.hostname or "") + u.path
    return u[:-4] if u.endswith(".git") else u.rstrip("/")


def _origin(path):
    r = code.git(path, "remote", "get-url", "origin", check=False)
    return r.stdout.strip() if r.returncode == 0 else ""


def find_local_repo(repos, name):
    """完整路径（group/sub/project）→ 代码目录里 origin 指向该项目的仓库名；没有时返回 None。
    只读同名目录（project 或 plan_dirs 生成的 group_sub_project）的 origin，不逐个查全部仓库。"""
    want = name.strip("/").lower()
    if "/" not in want:
        return None
    last = want.rsplit("/", 1)[-1]
    for repo, path in repos.items():
        base = os.path.basename(path).lower()
        if base != last and not base.endswith("_" + last):
            continue
        if _norm_url(_origin(path)).partition("/")[2] == want:
            return repo
    return None


def plan_dirs(scfg, projects, manifest):
    """项目 → 本地目录名。已登记的沿用；同名项目（不同组下 path 相同）改用 组_子组_项目 以免冲突。"""
    known = {int(k): v["dir"] for k, v in manifest["projects"].items()}
    counts = {}
    for p in projects:
        counts[p["path"]] = counts.get(p["path"], 0) + 1
    taken = set(known.values())
    for p in projects:
        if p["id"] in known:
            p["dir"] = known[p["id"]]
            continue
        full = p["path_with_namespace"].replace("/", "_")
        name = p["path"] if counts[p["path"]] == 1 else full
        target = os.path.join(scfg["dir"], name)
        conflict = name in taken
        if not conflict and os.path.exists(target):
            # 已有同名目录但不是这个项目（普通目录或别的仓库）：换用带命名空间的名字；是同一项目则直接接管（只 fetch）
            conflict = not code._is_repo(target) or _norm_url(_origin(target)) != _norm_url(p["url"])
        if conflict:
            name = full
        p["dir"] = name
        taken.add(name)
    return projects


# ---------------------------------------------------------------- clone / fetch

def _git_err(r):
    """git 失败输出里只取 fatal/error/remote 行（去掉进度与本地路径噪音），便于在状态里阅读。"""
    text = (r.stderr or r.stdout or "").strip()
    keep = [ln.strip() for ln in text.splitlines()
            if ln.strip().lower().startswith(("fatal:", "error:", "remote:"))]
    if keep:
        return "；".join(keep)[:300]
    return (text.splitlines()[-1] if text else "未知错误")[:300]


def _sync_one(scfg, p, manifest):
    """返回 (动作, 错误)。动作：cloned / updated / adopted。"""
    path = os.path.join(scfg["dir"], p["dir"])
    git_options = {"auth": scfg["auth"]} if scfg.get("source") else {}
    managed = str(p["id"]) in manifest["projects"]
    with code._Lock(scfg["code"], "repo-" + p["dir"]):
        if not os.path.exists(path):
            # A killed clone may leave read-only pack files on Windows. Use
            # a fresh staging directory rather than reusing that residue.
            tmp = tempfile.mkdtemp(prefix=".%s.cloning-" % p["dir"], dir=scfg["dir"])
            # blob:none：只下载提交与目录树，文件内容在检出/查看时按需获取，几十个仓库也只占少量磁盘
            r = code.git(scfg["dir"], "-c", "core.longpaths=true", "clone", "--filter=blob:none", "--no-tags", p["url"], tmp,
                         timeout=1800, check=False, **git_options)
            if r.returncode != 0:
                code.rmtree_force(tmp)
                return None, _git_err(r)
            os.rename(tmp, path)
            action, managed = "cloned", True
        elif not code._is_repo(path):
            return None, "目录已存在但不是 git 仓库：%s" % path
        else:
            if managed and _origin(path) != p["url"]:
                code.git(path, "remote", "set-url", "origin", p["url"], check=False)
            r = code.git(path, "fetch", "--prune", "--no-tags", "origin", timeout=900, check=False, **git_options)
            if r.returncode != 0:
                return None, _git_err(r)
            action = "updated" if managed else "adopted"
        db = p["default_branch"]
        if db and code._ref_exists(path, "refs/remotes/origin/" + db):
            code.git(path, "symbolic-ref", "refs/remotes/origin/HEAD", "refs/remotes/origin/" + db, check=False)
            if managed:  # 只对本脚本 clone 的仓库强制对齐工作区；用户自己的仓库不动
                code.git(path, "reset", "-q", "--hard", "origin/" + db, timeout=600, check=False, **git_options)
        # 刷新 code_core 的 fetch 节流时间戳，code_locate 不必马上再 fetch
        with open(os.path.join(code._cache_dir(scfg["code"], "fetch"), p["dir"] + ".stamp"), "w"):
            pass
        if managed:
            manifest["projects"][str(p["id"])] = {"dir": p["dir"], "path": p["path_with_namespace"],
                                                  "url": p["url"]}
        return action, None


# 进程内的按需 clone 任务：path_with_namespace → {"started", "running", "error"}；跨进程重复由 repo-sync 锁兜底
_ON_DEMAND = {}
_ON_DEMAND_LOCK = threading.Lock()


def clone_on_demand(scfg, name, then=None):
    """code_* 指定的仓库不在代码目录时在后台 clone，不等下一次定时同步，也不阻塞本次调用。
    与定时同步共用凭据、拉取协议、排除规则、目录命名与清单，因此只会 clone 同步范围内的项目。
    name 可以是项目 path（check-poct）或完整路径（group/sub/check-poct），在同步范围内唯一匹配才 clone。
    查找项目在前台完成（不存在、重名、上次失败时抛 ElkError）；clone 交给后台线程，返回“稍后重试”的说明。
    then(目录名)：clone 成功后在同一后台线程里接着执行（code_prepare 用它准备 worktree 并开始建索引）。"""
    bad = gitlab_auth.problem(scfg["auth"])
    if bad:
        raise core.ElkError(bad)
    if not scfg["dir"]:
        raise core.ElkError("未配置同步目录：请设置 ELK_CODE_ROOT 或 ELK_REPO_SYNC_DIR")
    check_login(scfg)
    want = name.strip("/").lower()
    hits = [p for p in list_projects(scfg, search=want.rsplit("/", 1)[-1])
            if want in (p["path"].lower(), p["path_with_namespace"].lower())]
    if not hits:
        raise core.ElkError("代码目录和 GitLab 同步范围内都没有仓库 %s（code_repos 可查看同步范围）" % name)
    if len(hits) > 1:
        raise core.ElkError("GitLab 上有多个项目叫 %s，请传完整路径：%s"
                            % (name, ", ".join(p["path_with_namespace"] for p in hits)))
    key = hits[0]["path_with_namespace"]
    with _ON_DEMAND_LOCK:
        job = _ON_DEMAND.get(key)
        if job and job["running"]:
            return "仓库 %s 正在后台 clone（已 %d 秒），稍后再调用；本次请改用本机仓库分析" % (key, time.time() - job["started"])
        if job and job["error"]:
            del _ON_DEMAND[key]  # 失败只报告一次，下次调用重新 clone
            raise core.ElkError("仓库 %s 上次后台 clone 失败：%s；再次调用会重试" % (key, job["error"]))
        _ON_DEMAND[key] = {"started": time.time(), "running": True, "error": None}
    threading.Thread(target=_clone_in_background, args=(scfg, hits[0], then), name="clone-" + hits[0]["path"],
                     daemon=True).start()
    return ("仓库 %s 不在代码目录，已开始后台 clone（定时同步进行中时排在其后），"
            "稍后再调用；本次请改用本机仓库分析" % key)


def _clone_in_background(scfg, p, then=None):
    key, err = p["path_with_namespace"], None
    try:
        os.makedirs(scfg["dir"], exist_ok=True)
        with code._Lock(scfg["code"], "repo-sync"):  # 与定时同步（含其他进程）互斥，清单读写不交错
            manifest = _load_manifest(scfg)
            p = plan_dirs(scfg, choose_transport(scfg, [p]), manifest)[0]
            action, err = _sync_one(scfg, p, manifest)
            if not err:
                _save_manifest(scfg, manifest)
        if not err:
            code._MEMO.clear()  # 新仓库立即可被 code_* 发现
            _log(scfg, "+ 按需%s %s → %s" % ("clone" if action == "cloned" else "接管", key, p["dir"]))
    except Exception as exc:  # noqa: BLE001 — 后台线程不能把异常抛丢，结果留给下一次调用
        err = str(exc)[:300]
    if err:
        _log(scfg, "✘ 按需 clone %s：%s" % (key, err))
    with _ON_DEMAND_LOCK:
        if err:
            _ON_DEMAND[key] = dict(_ON_DEMAND[key], running=False, error=err)
        else:
            _ON_DEMAND.pop(key, None)
    if then and not err:
        try:
            then(p["dir"])
        except Exception as exc:  # noqa: BLE001 — 只影响后续准备，下一次调用 code_prepare 会重新准备
            _log(scfg, "✘ 按需 clone %s 后准备 worktree/索引失败：%s" % (key, str(exc)[:200]))


def on_demand_jobs():
    """code_repos 展示用：进行中或失败未报告的按需 clone。"""
    with _ON_DEMAND_LOCK:
        return {k: dict(v) for k, v in _ON_DEMAND.items()}


# ---------------------------------------------------------------- GitNexus 预建索引

def _run_index(ccfg, wt, name, sha, timeout):
    """同步地建索引（逐个进行，避免几十个仓库同时建索引压垮机器）；登记任务文件，期间 code_prepare 会看到“构建中”。"""
    log = os.path.join(code._cache_dir(ccfg, "index"), name + ".log")
    with open(log, "w", encoding="utf-8") as out:
        with code._Lock(ccfg, "wt-" + name):
            if not os.path.isdir(wt) or not os.path.exists(os.path.join(wt, ".git")):
                return "工作树已不存在"
            if code.index_state(ccfg, wt, name)["state"] == "building":
                return None
            proc = subprocess.Popen(code.gitnexus_argv(ccfg, "analyze", "--index-only", "--name", name, wt), cwd=wt,
                                    env=code._gitnexus_env(ccfg), stdout=out, stderr=subprocess.STDOUT,
                                    stdin=subprocess.DEVNULL)
            code._write_json_atomic(code._index_file(ccfg, name), {
                "pid": proc.pid, "commit": sha, "log": log,
                "started": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
            })
        try:
            proc.wait(timeout=timeout)
        except subprocess.TimeoutExpired:
            proc.kill()
            proc.wait()
            return "超时（%ds）" % timeout
    return None if code._log_succeeded(log) else "失败，见 %s" % log


def prebuild_indexes(scfg, repo_dirs, report):
    ccfg = scfg["code"]
    gn = code.gitnexus(ccfg)
    if gn.get("error"):
        report["index_skipped"] = gn["error"]
        return
    conf = core.load_config()
    envs = []
    for name in scfg["index_envs"]:
        try:
            envs.append(core.get_env(conf, name))
        except core.ElkError as e:
            report["index_failed"].append({"repo": "-", "env": name, "error": str(e)[:200]})
    code._MEMO.clear()
    for d in repo_dirs:
        if scfg["index_repos"] and not any(fnmatch.fnmatch(d, pat) for pat in scfg["index_repos"]):
            continue
        repo_path = os.path.join(scfg["dir"], d)
        for env in envs:
            try:
                branch = code.env_branch(ccfg, repo_path, env)
            except core.ElkError:
                continue  # 该仓库没有这个环境的分支（未部署到该环境），跳过
            try:
                head = code.commit_info(repo_path, "origin/" + branch)
                info = {"repo": code.repo_name(ccfg, repo_path), "repo_path": repo_path}
                ctx = {"branch": branch, "head": head, "commit": head}
                wt, name, st, _, sha = code.ensure_worktree(ccfg, info, ctx, want_index=False)
                if st["state"] == "fresh":
                    report["index_fresh"] += 1
                    continue
                if st["state"] == "building":
                    continue
                err = _run_index(ccfg, wt, name, sha, scfg["index_timeout"])
                if err:
                    report["index_failed"].append({"repo": name, "env": env["_name"], "error": err})
                else:
                    report["indexed"].append(name)
                    _log(scfg, "索引完成 %s" % name)
            except core.ElkError as e:
                report["index_failed"].append({"repo": d, "env": env["_name"], "error": str(e)[:200]})


_REFRESH_LOCK = threading.Lock()


def refresh_worktrees(ccfg, timeout=3600):
    """把缓存里的分支 worktree 推进到远程分支最新提交，并逐个增量更新 GitNexus 索引，让有人在用的仓库保持最新。
    只处理已有的分支 worktree（闲置清理会删掉长期不用的，所以范围就是近期用过的仓库/分支）；
    按 commit 的 worktree、使用中（ELK_CODE_LEASE 内，ensure_worktree 不推进）、索引构建中的跳过。
    不记为“使用”，不会让闲置的 worktree 逃过清理。返回 {"indexed", "fresh", "skipped", "failed"}。"""
    report = {"indexed": [], "fresh": 0, "skipped": [], "failed": []}
    gn = code.gitnexus(ccfg)
    if gn.get("error"):
        report["skipped"].append("全部：%s" % gn["error"])
        return report
    if not _REFRESH_LOCK.acquire(blocking=False):
        report["skipped"].append("全部：上一次刷新尚未结束")
        return report
    try:
        base = code._cache_dir(ccfg, "worktrees")
        for entry in sorted(os.listdir(base)):
            wt = os.path.join(base, entry)
            if ".stale-" in entry or not os.path.exists(os.path.join(wt, ".git")):
                continue
            src = code.worktree_source(ccfg, entry, wt)
            if not src:
                continue
            repo_path, branch = src
            try:
                code.fetch(ccfg, repo_path)  # 节流：ELK_CODE_FETCH_TTL 内 fetch 过就跳过
                head = code.commit_info(repo_path, "origin/" + branch)
                info = {"repo": code.repo_name(ccfg, repo_path), "repo_path": repo_path}
                ctx = {"branch": branch, "head": head, "commit": head}
                if code.worktree_name(info, ctx) != entry:
                    report["skipped"].append("%s：仓库名已变化" % entry)
                    continue
                wt, name, st, _, sha = code.ensure_worktree(ccfg, info, ctx, want_index=False, touch=False)
                if st["state"] == "fresh":
                    report["fresh"] += 1
                    continue
                if st["state"] == "building":
                    report["skipped"].append("%s：索引构建中" % entry)
                    continue
                err = _run_index(ccfg, wt, name, sha, timeout)
                if err:
                    report["failed"].append({"repo": name, "error": err})
                else:
                    report["indexed"].append(name)
            except core.ElkError as e:  # 远程分支已删除、仓库已移走等：只影响这一个 worktree
                report["failed"].append({"repo": entry, "error": str(e)[:200]})
    finally:
        _REFRESH_LOCK.release()
    return report


def start_refresher(ccfg, log):
    """后台线程：每 ELK_CODE_REFRESH_INTERVAL 秒刷新一次已有分支 worktree 与索引；仓库同步进行中时跳过（同步结束会刷新）。"""
    if ccfg["refresh_interval"] <= 0:
        return

    def loop():
        while True:
            time.sleep(ccfg["refresh_interval"])
            if _RUN_LOCK.locked():
                continue
            try:
                r = refresh_worktrees(ccfg)
                if r["indexed"] or r["failed"]:
                    log("worktree 刷新：更新索引 %d（%s），已是最新 %d，失败 %d" % (
                        len(r["indexed"]), ",".join(r["indexed"]), r["fresh"], len(r["failed"])))
            except Exception as e:  # noqa: BLE001 — 定时线程不能因任何异常退出
                log("worktree 刷新失败：%s" % e)

    threading.Thread(target=loop, name="worktree-refresh", daemon=True).start()


# ---------------------------------------------------------------- 一次完整同步

def run_sync(scfg, index=True, progress=None):
    """同步一次并写状态文件，返回报告。跨进程互斥：CLI 与服务进程不会同时同步。"""
    say = progress or (lambda m: None)
    bad = gitlab_auth.problem(scfg["auth"])
    if bad:
        raise core.ElkError(bad)
    if not scfg["dir"]:
        raise core.ElkError("未配置同步目录：请设置 ELK_CODE_ROOT 或 ELK_REPO_SYNC_DIR")
    if not _RUN_LOCK.acquire(blocking=bool(scfg.get("source"))):
        raise core.ElkError("同步正在进行中")
    try:
        os.makedirs(scfg["dir"], exist_ok=True)
        with code._Lock(scfg["code"], "repo-sync"):
            return _run_sync(scfg, index, say)
    finally:
        _RUN_LOCK.release()


def _run_sync(scfg, index, say):
    start = time.time()
    report = {"started": datetime.now().strftime("%Y-%m-%d %H:%M:%S"), "running": True, "total": 0,
              "cloned": [], "updated": 0, "adopted": [], "failed": [], "stale": [],
              "indexed": [], "index_fresh": 0, "index_failed": [], "index_skipped": None}
    _write_status(scfg, report)
    if not scfg.get("source"):
        scfg["auth"] = gitlab_auth.load()  # 每次重新检测：本机凭据或 SSH 配置变化后下次同步即生效
    try:
        report["user"] = check_login(scfg)
        projects = list_projects(scfg)
        if scfg.get("source"):
            for project in projects:
                parts = project["path_with_namespace"].split("/")
                if any(not re.fullmatch(r"[\w.-]+", part) or part in (".", "..") for part in parts):
                    raise core.ElkError("GitLab 返回了无效的项目路径")
                project["path"] = parts[-1]
                project["http_url"] = scfg["url"] + "/" + "/".join(map(urllib.parse.quote, parts)) + ".git"
        projects = choose_transport(scfg, projects)
        report["auth"] = gitlab_auth.describe(scfg["auth"])
        report["detect"] = scfg["auth"]["detect"]
    except core.ElkError as e:
        report["detect"] = scfg["auth"]["detect"]
        report.update(running=False, error=str(e), finished=datetime.now().strftime("%Y-%m-%d %H:%M:%S"))
        _write_status(scfg, report)
        say(_log(scfg, "同步失败：%s" % e))
        raise
    manifest = _load_manifest(scfg)
    plan_dirs(scfg, projects, manifest)
    report["total"] = len(projects)
    say(_log(scfg, "以 %s 登录，开始同步 %d 个项目 → %s" % (report["user"], len(projects), scfg["dir"])))
    lock = threading.Lock()

    def one(p):
        try:
            action, err = _sync_one(scfg, p, manifest)
        except (OSError, core.ElkError) as exc:
            action, err = None, str(exc)[:300]
        with lock:
            if err:
                report["failed"].append({"repo": p["path_with_namespace"], "error": err})
                say(_log(scfg, "✘ %s：%s" % (p["path_with_namespace"], err)))
            elif action == "cloned":
                report["cloned"].append(p["dir"])
                say(_log(scfg, "+ clone %s → %s" % (p["path_with_namespace"], p["dir"])))
            elif action == "adopted":
                report["adopted"].append(p["dir"])
            else:
                report["updated"] += 1

    with ThreadPoolExecutor(max_workers=scfg["jobs"]) as pool:
        list(pool.map(one, projects))
    live = {str(p["id"]) for p in projects}
    report["stale"] = sorted(v["path"] for k, v in manifest["projects"].items() if k not in live)
    _save_manifest(scfg, manifest)
    code._MEMO.clear()  # 新仓库立即可被 code_* 发现
    say(_log(scfg, "仓库同步完成：新增 %d，更新 %d，失败 %d，耗时 %ds"
             % (len(report["cloned"]), report["updated"], len(report["failed"]), time.time() - start)))
    if index and scfg["index_envs"]:
        ok_dirs = sorted({p["dir"] for p in projects} - {f["repo"] for f in report["failed"]})
        say(_log(scfg, "预建索引：环境 %s" % ",".join(scfg["index_envs"])))
        prebuild_indexes(scfg, ok_dirs, report)
        say(_log(scfg, "索引：新建/更新 %d，已是最新 %d，失败 %d%s" % (
            len(report["indexed"]), report["index_fresh"], len(report["index_failed"]),
            "（跳过：%s）" % report["index_skipped"] if report["index_skipped"] else "")))
    if index:
        r = refresh_worktrees(scfg["code"], scfg["index_timeout"])
        report["refreshed"] = r["indexed"]
        report["index_failed"] += [dict(f, env="刷新") for f in r["failed"]]
        say(_log(scfg, "已有分支 worktree 刷新：更新索引 %d，已是最新 %d，失败 %d" % (
            len(r["indexed"]), r["fresh"], len(r["failed"]))))
    report.update(running=False, finished=datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
                  seconds=int(time.time() - start))
    _write_status(scfg, report)
    return report


def _write_status(scfg, report):
    try:
        data = dict(report)
        if scfg["interval"] > 0 and not report.get("running"):
            data["next_run"] = datetime.fromtimestamp(time.time() + scfg["interval"]).strftime("%Y-%m-%d %H:%M:%S")
        tmp = status_path(scfg) + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False, indent=1)
        os.replace(tmp, status_path(scfg))
    except OSError:
        pass


def read_status(scfg):
    try:
        with open(status_path(scfg), encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return None


# ---------------------------------------------------------------- 定时与触发

_SCHEDULED = False


def configured_sources():
    import gitlab_sources
    legacy = load_sync_config()
    return ([legacy] if legacy else []) + gitlab_sources.configs()


def start_scheduler(scfg, log, first_delay=15):
    """后台线程：启动后稍等片刻同步一次，之后按间隔同步；request_sync() 可提前唤醒。interval=0 时只响应手动触发。"""
    global _SCHEDULED
    _SCHEDULED = True

    def loop():
        interval = _sync_interval(os.environ)
        _TRIGGER.wait(first_delay if interval > 0 else None)
        while True:
            _TRIGGER.clear()
            try:
                for config in configured_sources():
                    try:
                        st = run_sync(config)
                        log("仓库同步完成：%s，%s 个项目，失败 %s" % (config["url"], st["total"], len(st["failed"])))
                    except Exception as exc:
                        log("仓库同步失败：%s" % exc)
            except Exception as exc:
                log("无法读取同步来源：%s" % exc)
            _TRIGGER.wait(interval if interval > 0 else None)

    threading.Thread(target=loop, name="repo-sync", daemon=True).start()


def request_sync(scfg):
    """手动触发一次后台同步。有调度线程时唤醒它，否则（stdio 进程）单独起线程。已在同步中返回 False。"""
    if _RUN_LOCK.locked():
        return False
    if _SCHEDULED:
        _TRIGGER.set()
    else:
        threading.Thread(target=_run_quietly, args=(scfg,), name="repo-sync-once", daemon=True).start()
    return True


def _run_quietly(configs):
    for config in configs if isinstance(configs, list) else [configs]:
        try:
            run_sync(config)
        except Exception:  # 错误已写入来源状态，继续处理下一来源
            pass


# ---------------------------------------------------------------- 展示

def describe(scfg, grep=None):
    if scfg is None:
        return ("未配置 GitLab 仓库同步。在服务端 .env 中设置 ELK_GITLAB_URL 与 ELK_GITLAB_TOKEN"
                "（read_api + read_repository）后，会定时把有权限的仓库同步到代码目录。")
    lines = ["# GitLab 仓库同步",
             "GitLab: %s" % scfg["url"],
             "认证: %s" % (gitlab_auth.problem(scfg["auth"]) or (read_status(scfg) or {}).get("auth")
                          or gitlab_auth.describe(scfg["auth"])),
             "范围: %s%s" % ("组 " + ",".join(scfg["groups"]) if scfg["groups"]
                                          else "账号可访问的全部项目",
                                          "  排除: " + ",".join(scfg["exclude"]) if scfg["exclude"] else ""),
             "目录: %s  间隔: %s  预建索引: %s" % (
                 scfg["dir"], "%d 小时" % (scfg["interval"] // 3600) if scfg["interval"] >= 3600
                 else ("%d 秒" % scfg["interval"] if scfg["interval"] else "关闭（仅手动）"),
                 ",".join(scfg["index_envs"]) or "不预建")]
    st = read_status(scfg)
    if not st:
        lines.append("状态: 尚未同步过")
    else:
        if st.get("running"):
            lines.append("状态: 同步中（开始于 %s）" % st["started"])
        elif st.get("error"):
            lines.append("状态: 上次同步失败（%s）：%s" % (st.get("finished"), st["error"]))
        else:
            lines.append("上次同步: %s（耗时 %ss，账号 %s）  共 %s 个项目，新增 %d，更新 %d，失败 %d%s" % (
                st.get("finished"), st.get("seconds", "-"), st.get("user", "-"), st.get("total"),
                len(st.get("cloned", [])),
                st.get("updated", 0), len(st.get("failed", [])),
                "  下次: %s" % st["next_run"] if st.get("next_run") else ""))
            if st.get("indexed") or st.get("index_failed") or st.get("index_fresh"):
                lines.append("索引: 新建/更新 %d，已是最新 %d，失败 %d" % (
                    len(st.get("indexed", [])), st.get("index_fresh", 0), len(st.get("index_failed", []))))
            if st.get("refreshed"):
                lines.append("已有分支 worktree 推进并更新索引: %s" % ", ".join(st["refreshed"][:20]))
        for d in st.get("detect", []):
            lines.append("  · " + d)
        for f in st.get("failed", [])[:10]:
            lines.append("  ✘ %s：%s" % (f["repo"], f["error"][:160]))
        for f in st.get("index_failed", [])[:10]:
            lines.append("  ✘ 索引 %s（%s）：%s" % (f["repo"], f["env"], f["error"][:160]))
        if st.get("stale"):
            lines.append("已无权限或已删除（本地保留，未删除）: %s" % ", ".join(st["stale"][:20]))
    for key, job in sorted(on_demand_jobs().items()):
        lines.append("  %s 按需 clone %s%s" % ("…" if job["running"] else "✘", key, "：进行中（已 %d 秒）" % (
            time.time() - job["started"]) if job["running"] else "：%s" % job["error"][:160]))
    m = _load_manifest(scfg)["projects"]
    items = sorted((v["dir"], v["path"]) for v in m.values())
    if grep:
        items = [i for i in items if grep.lower() in (i[0] + " " + i[1]).lower()]
    lines.append("\n# 自动管理的仓库（%d；同步时允许重置工作区）" % len(items))
    lines += ["%-36s %s" % i for i in items[:300]]
    managed = {os.path.realpath(os.path.join(scfg["dir"], v["dir"])) for v in m.values()}
    existing = [(n, p) for n, p in code.repo_map(scfg["code"]).items()
                if os.path.realpath(p) not in managed]
    if grep:
        existing = [(n, p) for n, p in existing if grep.lower() in (n + " " + p).lower()]
    lines.append("\n# 已有本地仓库（%d；不重置工作区，仅同步远程引用）" % len(existing))
    lines += ["%-36s %s" % item for item in existing[:300]]
    return "\n".join(lines)
