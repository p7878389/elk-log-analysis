"""只扫描配置的缓存目录；快照供总览和磁盘明细页共用。"""
import json
import os
import shutil
import stat
import time

import code_core as code
import diag
import repo_sync


def directory_version(st):
    return "%x-%x-%x" % (st.st_dev, st.st_ino, st.st_ctime_ns)


def worktree_row(cfg, base, entry):
    path = os.path.join(base, entry)
    st = os.lstat(path)
    if not stat.S_ISDIR(st.st_mode):
        return None
    name = entry.split(".stale-")[0]
    residue = name != entry or not os.path.exists(os.path.join(path, ".git"))
    exact = bool(code.EXACT_SUFFIX.search(name))
    threshold = cfg["gc_exact_days"] if exact else cfg["gc_days"]
    idle = (time.time() - code._last_used(cfg, path, name)) / 86400
    size = code._du(path)
    idx = code._du(os.path.join(path, ".gitnexus"))
    age = code._lease_age(cfg, name)
    row = dict(name=entry, version=directory_version(st), kind="residue" if residue else "exact" if exact else "branch",
               size=size, index_bytes=idx, source_bytes=max(0, size-idx), idle_days=idle,
               limit_days=threshold, leased=age is not None and age < cfg["lease"],
               state="residue", dirty=None, commit=None)
    if not residue:
        head = code.git(path, "rev-parse", "HEAD", check=False)
        dirty = code.git(path, "status", "--porcelain", check=False)
        row.update(commit=head.stdout.strip() if not head.returncode else None,
                   dirty=bool(dirty.stdout.strip()) if not dirty.returncode else None)
        try:
            row["state"] = code.index_state(cfg, path, name)["state"]
        except (OSError, ValueError, code.core.ElkError):
            row["state"] = "unknown"
    row["protected"] = code.worktree_protected(cfg, name)
    row["expired"] = threshold > 0 and idle >= threshold and not row["protected"]
    return row


def runtime_inventory(cache, base, repositories):
    names = {name for name in os.listdir(base) if os.path.isdir(os.path.join(base,name)) and ".stale-" not in name}
    orphans = []
    for folder, suffixes in (("lease", (".stamp",)), ("index", (".json", ".log"))):
        path = os.path.join(cache, folder)
        if os.path.isdir(path):
            for name in os.listdir(path):
                stem, suffix = os.path.splitext(name)
                if suffix in suffixes and stem not in names:
                    orphans.append(folder + "/" + name)
    root = os.path.realpath(base)
    def missing(path):
        return isinstance(path,str) and os.path.realpath(os.path.dirname(path)) == root and not os.path.lexists(path)
    registry = []
    if os.path.isfile(diag.GITNEXUS_REGISTRY):
        with open(diag.GITNEXUS_REGISTRY, encoding="utf-8") as stream:
            loaded = json.load(stream)
            if isinstance(loaded, list):
                registry = loaded
    return {"运行时孤儿文件": sorted(orphans),
            "失效索引登记": sorted(r["path"] for r in registry if isinstance(r,dict) and missing(r.get("path"))),
            "失效工作树登记": sorted(p for repo in repositories for p in diag._registered_worktrees(repo) if missing(p))}


def collect():
    cfg = code.load_code_config()
    cache = code._cache_dir(cfg)
    base = code._cache_dir(cfg, "worktrees")
    trees, repos, errors = [], [], []
    for entry in sorted(os.listdir(base)):
        try:
            row = worktree_row(cfg, base, entry)
            if row:
                trees.append(row)
        except FileNotFoundError:
            continue
        except (OSError, ValueError, code.core.ElkError) as exc:
            errors.append("%s：%s" % (entry, exc))
    trees.sort(key=lambda r: r["size"], reverse=True)
    managed = {}
    for source in repo_sync.configured_sources():
        if not source["dir"]:
            continue
        stale = set((repo_sync.read_status(source) or {}).get("stale", []))
        for entry in repo_sync._load_manifest(source).get("projects", {}).values():
            if isinstance(entry, dict) and entry.get("dir"):
                path = os.path.realpath(os.path.join(source["dir"], entry["dir"]))
                managed[path] = dict(entry, stale=entry.get("path") in stale)
    disks = {}
    for root in [cache] + list(cfg["roots"]):
        if os.path.isdir(root):
            d = shutil.disk_usage(root)
            disks[root] = dict(total=d.total, used=d.used, free=d.free)
    repo_paths = {}
    if cfg["roots"]:
        try:
            repo_paths = code.repo_map(cfg)
            for name, path in repo_paths.items():
                info = managed.get(os.path.realpath(path), {})
                marker = os.path.join(path, ".git", "FETCH_HEAD")
                repos.append(dict(name=name, size=code._du(path), gitlab_path=info.get("path"),
                                  kind="stale" if info.get("stale") else "managed" if info else "local",
                                  fetched=os.path.getmtime(marker) if os.path.isfile(marker) else None))
        except (OSError, ValueError, code.core.ElkError) as exc:
            errors.append("仓库：%s" % exc)
    counts = dict.fromkeys(("fresh","stale","building","failed","missing","residue"), 0)
    for row in trees:
        counts[row["state"]] = counts.get(row["state"], 0) + 1
    counts["total"] = len(trees)
    disk = disks[cache]
    try:
        runtime = runtime_inventory(cache, base, repo_paths.values())
    except (OSError, ValueError) as exc:
        runtime = {}
        errors.append("运行时登记：%s" % exc)
    logs_size = sum(e.stat(follow_symlinks=False).st_size for e in os.scandir(cache)
                    if e.is_file(follow_symlinks=False) and ".log" in e.name)
    volumes = {"工作树源码": sum(r["source_bytes"] for r in trees),
               "工作树索引": sum(r["index_bytes"] for r in trees),
               "主仓库": sum(r["size"] for r in repos),
               "索引任务及日志": logs_size + code._du(os.path.join(cache,"index")) + code._du(os.path.join(cache,"repo-sync"))}
    if os.path.isfile(diag.GITNEXUS_REGISTRY):
        try:
            volumes["GitNexus 注册表"] = os.path.getsize(diag.GITNEXUS_REGISTRY)
        except OSError:
            pass
    if os.path.isdir("/opt/gitnexus"):
        volumes["GitNexus 工具卷"] = code._du("/opt/gitnexus")
    return dict(cache_path=cache, disk_total_bytes=disk["total"], disk_used_bytes=disk["used"],
                disk_free_bytes=disk["free"], disk_used_pct=round(100*disk["used"]/disk["total"], 1) if disk["total"] else 0,
                worktrees_bytes=sum(r["size"] for r in trees), worktrees_code_bytes=sum(r["source_bytes"] for r in trees),
                worktrees_index_bytes=sum(r["index_bytes"] for r in trees), repos_bytes=sum(r["size"] for r in repos),
                repo_count=len(repos), worktree_counts=counts,
                expired_count=sum(1 for r in trees if r.get("expired")),
                reclaimable_bytes=sum(r["size"] for r in trees if r.get("expired")),
                top_worktrees=[{"name": r["name"], "size": r["size"], "state": r["state"], "kind": r["kind"],
                                "idle_days": round(r["idle_days"], 1), "expired": bool(r["expired"])}
                               for r in trees[:5]],
                runtime_anomaly_count=sum(len(v) for v in runtime.values()),
                gc_policy=dict(branch_days=cfg["gc_days"],
                exact_days=cfg["gc_exact_days"], lease_sec=cfg["lease"]), worktrees=trees,
                repositories=sorted(repos, key=lambda r:r["size"], reverse=True), partitions=disks, volumes=volumes, runtime=runtime, errors=errors)
