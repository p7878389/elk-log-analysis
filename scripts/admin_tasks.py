"""单实例维护任务。状态和审计事件先在同一事务提交，再投递 JSONL。"""
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing, contextmanager
from datetime import datetime
import json
import os
import sqlite3
import subprocess
import sys
import threading
import time
import uuid

import admin_audit
import code_core as code
import diag

_lock = threading.RLock()
_deliver_lock = threading.Lock()
_workers = {}
_initialized = set()
_pending_finishes = {}
_last_prune = {}
_PRUNE_INTERVAL = 60.0


def _event(db, task_id, phase, ok, detail):
    db.execute("""INSERT INTO task_audit (id,task_id,phase,ok,detail,ts)
                  VALUES (?,?,?,?,?,?)""", (uuid.uuid4().hex, task_id, phase, ok, detail,
                                           datetime.now().strftime("%Y-%m-%dT%H:%M:%S")))


def _is_clone_published(row):
    """在 _lock 之外探测 clone_manual 是否已完成目录发布（避免在全局锁内阻塞外部 git 子进程）。"""
    if not row or row.get("kind") != "clone" or not row.get("checkpoint"):
        return False
    try:
        stage = json.loads(row["checkpoint"])
        target = json.loads(row["target"]) if row.get("target") else {}
    except (ValueError, TypeError):
        return False
    if not isinstance(stage, dict) or stage.get("stage") != "cloning":
        return False
    local = stage.get("local")
    git_url = target.get("git_url") if isinstance(target, dict) else None
    if not local or not git_url or not os.path.isdir(os.path.join(local, ".git")):
        return False
    try:
        remote = code.git(local, "config", "--get", "remote.origin.url", timeout=5, check=False)
        return not remote.returncode and remote.stdout.strip() == git_url
    except (OSError, code.core.ElkError, subprocess.SubprocessError):
        return False


def _finish(db, task_id, result, error, clone_published=False):
    if error and clone_published:
        row = db.execute("SELECT checkpoint FROM tasks WHERE id=? AND kind='clone'", (task_id,)).fetchone()
        if row and row["checkpoint"]:
            try:
                stage = json.loads(row["checkpoint"])
            except ValueError:
                stage = None
            if isinstance(stage, dict) and stage.get("stage") == "cloning" and stage.get("repo"):
                # clone_manual 通过重命名一次性发布仓库；恢复这个已发布、尚未登记完成的窗口。
                db.execute("UPDATE tasks SET checkpoint=? WHERE id=?",
                           (json.dumps({"stage": "cloned", "repo": stage["repo"]}), task_id))
    db.execute("UPDATE tasks SET status=?,result=?,error=? WHERE id=?",
               ("failed" if error else "success", json.dumps(result, ensure_ascii=False), error, task_id))
    _event(db, task_id, "finished", not error, error or "任务完成")


def _deliver_pending(path):
    """在 _lock 之外执行磁盘审计落盘与重放查重，避免阻塞任务状态查询。"""
    with _deliver_lock:
        while True:
            with _lock, closing(sqlite3.connect(path)) as db, db:
                db.row_factory = sqlite3.Row
                event = db.execute("""SELECT e.*,t.kind,t.actor,t.target FROM task_audit e
                                      JOIN tasks t ON t.id=e.task_id ORDER BY e.rowid LIMIT 1""").fetchone()
                if not event:
                    return
                was_attempted = bool(event["attempted"])
                # 进程若在 JSONL 写入之后、SQLite 确认之前退出，下次按同一事件 ID 查重。
                db.execute("UPDATE task_audit SET attempted=1 WHERE id=?", (event["id"],))
                event = dict(event)
            warning = admin_audit.write_admin_audit(
                event["actor"], event["kind"], event["target"], event["ok"], event["detail"],
                task_id=event["task_id"], event_id=event["id"], phase=event["phase"],
                timestamp=event["ts"], replay=was_attempted, fail_closed=False)
            with _lock, closing(sqlite3.connect(path)) as db, db:
                if warning:
                    db.execute("UPDATE tasks SET audit_warning=? WHERE id=?", (warning, event["task_id"]))
                else:
                    db.execute("DELETE FROM task_audit WHERE id=?", (event["id"],))
            if warning:
                # 同次读取不反复尝试故障介质，后续查询继续投递。
                return


CODE_KINDS = {"index", "prepare", "clone"}


def _executor(kind):
    group = "code" if kind in CODE_KINDS else kind
    if group not in _workers:
        _workers[group] = ThreadPoolExecutor(max_workers=2 if group == "code" else 1, thread_name_prefix="admin-"+group)
    return _workers[group]


def _prune_history_db(db, path):
    now = time.monotonic()
    if now - _last_prune.get(path, 0.0) < _PRUNE_INTERVAL:
        return []
    _last_prune[path] = now
    expired = """status IN ('success','failed') AND id NOT IN (SELECT task_id FROM task_audit)
                 AND (created < ? OR id NOT IN (SELECT id FROM tasks ORDER BY created DESC LIMIT 200))"""
    cutoff = (time.time() - 30 * 86400,)
    rows = db.execute("SELECT checkpoint FROM tasks WHERE " + expired, cutoff).fetchall()
    if not rows:
        return []
    db.execute("DELETE FROM tasks WHERE " + expired, cutoff)
    db.commit()
    def run_ids(records):
        out = set()
        for r in records:
            if not r["checkpoint"]:
                continue
            try:
                val = json.loads(r["checkpoint"])
            except ValueError:
                continue
            if isinstance(val, dict) and val.get("run_id"):
                out.add(val["run_id"])
        return out
    dropped = run_ids(rows) - run_ids(db.execute("SELECT checkpoint FROM tasks WHERE checkpoint IS NOT NULL"))
    return [rid for rid in dropped
            if isinstance(rid, str) and len(rid) == 32 and all(c in "0123456789abcdef" for c in rid)]


def _remove_run_files(cache, run_ids):
    for run_id in run_ids:
        for suffix in (".json", ".log"):
            try:
                os.remove(os.path.join(cache, "index", "runs", run_id + suffix))
            except FileNotFoundError:
                pass
            except OSError as exc:
                print("索引历史清理失败：%s" % exc, file=sys.stderr)


def _db_path():
    return os.path.join(code._cache_dir(code.load_code_config()), "admin-tasks.db")


def flush_for_audit():
    path = _db_path()
    if os.path.isfile(path):
        with database(path):
            pass
        _deliver_pending(path)


@contextmanager
def database(path=None):
    path = path or _db_path()
    clone_candidates = []
    with _lock, closing(sqlite3.connect(path)) as db, db:
        db.row_factory = sqlite3.Row
        if path not in _initialized or not db.execute("SELECT 1 FROM sqlite_master WHERE name='tasks'").fetchone():
            db.execute("PRAGMA journal_mode=WAL")
            db.execute("""CREATE TABLE IF NOT EXISTS tasks
                (id TEXT PRIMARY KEY, kind TEXT, target TEXT, actor TEXT, created REAL,
                 status TEXT, result TEXT, error TEXT, audit_warning TEXT)""")
            db.execute("""CREATE TABLE IF NOT EXISTS task_audit
                (id TEXT PRIMARY KEY, task_id TEXT, phase TEXT, ok INTEGER, detail TEXT,
                 ts TEXT, attempted INTEGER NOT NULL DEFAULT 0)""")
            if "checkpoint" not in {c["name"] for c in db.execute("PRAGMA table_info(tasks)")}:
                db.execute("ALTER TABLE tasks ADD COLUMN checkpoint TEXT")
            for row in db.execute("SELECT id,kind,target,checkpoint FROM tasks WHERE status IN ('submitting','queued','running') AND kind='clone'").fetchall():
                clone_candidates.append(dict(row))
    # 耗时的外部 git 探测在 _lock 之外完成
    published_clones = {row["id"] for row in clone_candidates if _is_clone_published(row)}
    dropped_runs = []
    with _lock, closing(sqlite3.connect(path)) as db, db:
        db.row_factory = sqlite3.Row
        if path not in _initialized or not db.execute("SELECT 1 FROM sqlite_master WHERE name='tasks'").fetchone():
            resumed = []
            for row in db.execute("SELECT id,kind,checkpoint FROM tasks WHERE status IN ('submitting','queued','running')").fetchall():
                try:
                    cp = json.loads(row["checkpoint"]) if row["checkpoint"] else None
                except (ValueError, TypeError):
                    cp = None
                if row["kind"] in CODE_KINDS and isinstance(cp, dict) and "worktree" in cp:
                    resumed.append((row["id"], row["kind"], cp))
                else:
                    try:
                        _finish(db, row["id"], None, "服务重启，任务中断",
                                clone_published=row["id"] in published_clones)
                    except Exception as exc:
                        print("启动恢复任务 %s 失败：%s" % (row["id"], exc), file=sys.stderr)
            db.commit()
            _initialized.add(path)
            for rid, rkind, job in resumed:
                try:
                    from admin_code_jobs import observe
                    _executor(rkind).submit(_execute, path, rid, lambda j=job: observe(j))
                except Exception as exc:
                    print("恢复索引观察任务 %s 失败：%s" % (rid, exc), file=sys.stderr)
        # 临时 SQLite 写故障后仅重试终态提交，绝不重复执行维护操作。
        for task_id, entry in list(_pending_finishes.items()):
            task_path, result, error, clone_published = entry
            if task_path == path:
                _finish(db, task_id, result, error, clone_published=clone_published)
                db.commit()
                del _pending_finishes[task_id]
        dropped_runs = _prune_history_db(db, path)
        yield db
    if dropped_runs:
        _remove_run_files(os.path.dirname(path), dropped_runs)


def record(row):
    data = dict(row)
    try:
        job = json.loads(data.pop("checkpoint") or "{}")
    except ValueError:
        job = {}
    if not isinstance(job, dict):
        job = {}
    data["target"] = json.loads(data["target"])
    data["result"] = json.loads(data["result"]) if data["result"] else None
    if job.get("worktree"):
        data["log"] = ("index/runs/"+job["run_id"]+".log" if job.get("run_id") else "index/"+job["name"]+".log")
    if data["kind"] == "clone" and data["status"] == "failed" and (job.get("stage")=="cloned" or job.get("worktree")):
        data["retry"] = {"mode":"prepare", "arguments":{k:v for k,v in data["target"].items()
                                                        if k in ("repo","env","branch","commit","index")}}
    return data


def lookup(task_id=None):
    path = _db_path()
    with database(path):
        pass
    _deliver_pending(path)
    with database(path) as db:
        if task_id:
            row = db.execute("SELECT * FROM tasks WHERE id=? AND status != 'submitting'", (task_id,)).fetchone()
            return record(row) if row else None
        return {"items": [record(r) for r in db.execute(
            "SELECT * FROM tasks WHERE status != 'submitting' ORDER BY created DESC LIMIT 200")]}


def submit(kind, target, actor, run):
    key = json.dumps(target, ensure_ascii=False, sort_keys=True)
    path = _db_path()
    task_id = None
    with database(path) as db:
        row = db.execute("""SELECT * FROM tasks WHERE kind=? AND target=? AND
            (status IN ('queued','running') OR kind='gc') ORDER BY created DESC LIMIT 1""", (kind,key)).fetchone()
        if row:
            return record(row)
        task_id = uuid.uuid4().hex
        db.execute("INSERT INTO tasks (id,kind,target,actor,created,status,result,error,audit_warning) VALUES (?,?,?,?,?,'submitting',NULL,NULL,NULL)",
                   (task_id,kind,key,actor,time.time()))
        _event(db, task_id, "accepted", None, "提交任务")
        db.commit()
    try:
        _deliver_pending(path)
        with database(path) as db:
            pending = db.execute("SELECT 1 FROM task_audit WHERE task_id=?", (task_id,)).fetchone()
            if pending and kind not in ("doctor", "gc"):
                raise admin_audit.AuditWriteError("无法写入管理审计，操作已拒绝")
            if pending:
                db.execute("UPDATE tasks SET audit_warning=coalesce(audit_warning,?) WHERE id=?",
                           ("审计事件等待投递", task_id))
            db.execute("UPDATE tasks SET status='queued' WHERE id=?", (task_id,))
            db.commit()
            response = record(db.execute("SELECT * FROM tasks WHERE id=?", (task_id,)).fetchone())
            def save_checkpoint(job):
                with database(path) as state:
                    state.execute("UPDATE tasks SET checkpoint=? WHERE id=?", (json.dumps(job),task_id))
            work = (lambda: run(save_checkpoint)) if kind in CODE_KINDS else run
            _executor(kind).submit(_execute, path, task_id, work)
        return response
    except Exception as exc:
        # 已提交的 submitting/queued 行尚未派发，必须形成失败终态，不能留作后续请求的复用目标。
        error = diag._mask_text(str(exc))[:1000] or "任务提交失败"
        with _lock:
            _pending_finishes[task_id] = (path, None, error, False)
            try:
                with database(path):
                    pass
            except (sqlite3.Error, OSError):
                pass
        raise


def _execute(path, task_id, run):
    result, error = None, None
    try:
        with database(path) as db:
            db.execute("UPDATE tasks SET status='running' WHERE id=?", (task_id,))
        result = run()
        if isinstance(result, dict) and result.get("failed"):
            error = "部分操作失败，详见结果"
    except Exception as exc:
        error = diag._mask_text(str(exc))[:1000] or "任务执行失败"
    clone_published = False
    if error:
        row = None
        try:
            with _lock, closing(sqlite3.connect(path)) as db:
                db.row_factory = sqlite3.Row
                fetched = db.execute("SELECT id,kind,target,checkpoint FROM tasks WHERE id=? AND kind='clone'", (task_id,)).fetchone()
                row = dict(fetched) if fetched else None
        except (sqlite3.Error, OSError):
            row = None
        clone_published = _is_clone_published(row)
    with _lock:
        _pending_finishes[task_id] = (path, result, error, clone_published)
        try:
            with database(path):
                pass
        except (sqlite3.Error, OSError, code.core.ElkError) as exc:
            # 下一次查询或任务提交时重试同一终态事务。
            print("任务终态写入重试待定（%s）：%s" % (task_id, exc), file=sys.stderr)
    try:
        _deliver_pending(path)
    except (sqlite3.Error, OSError) as exc:
        print("任务审计投递失败（%s）：%s" % (task_id, exc), file=sys.stderr)
