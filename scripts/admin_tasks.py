"""单实例维护任务。状态和审计事件先在同一事务提交，再投递 JSONL。"""
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing, contextmanager
from datetime import datetime
import json
import os
import sqlite3
import sys
import threading
import time
import uuid

import admin_audit
import code_core as code
import diag

_lock = threading.RLock()
_workers = {}
_initialized = set()
_pending_finishes = {}


def _event(db, task_id, phase, ok, detail):
    db.execute("""INSERT INTO task_audit (id,task_id,phase,ok,detail,ts)
                  VALUES (?,?,?,?,?,?)""", (uuid.uuid4().hex, task_id, phase, ok, detail,
                                           datetime.now().strftime("%Y-%m-%dT%H:%M:%S")))


def _finish(db, task_id, result, error):
    if error:
        row = db.execute("SELECT target,checkpoint FROM tasks WHERE id=? AND kind='clone'", (task_id,)).fetchone()
        if row and row["checkpoint"]:
            stage = json.loads(row["checkpoint"])
            if stage.get("stage") == "cloning" and os.path.isdir(os.path.join(stage["local"], ".git")):
                # clone_manual 通过重命名一次性发布仓库；恢复这个已发布、尚未登记完成的窗口。
                remote = code.git(stage["local"], "config", "--get", "remote.origin.url", check=False)
                if not remote.returncode and remote.stdout.strip() == json.loads(row["target"])["git_url"]:
                    db.execute("UPDATE tasks SET checkpoint=? WHERE id=?",
                               (json.dumps({"stage":"cloned","repo":stage["repo"]}),task_id))
    db.execute("UPDATE tasks SET status=?,result=?,error=? WHERE id=?",
               ("failed" if error else "success", json.dumps(result, ensure_ascii=False), error, task_id))
    _event(db, task_id, "finished", not error, error or "任务完成")


def _deliver(db):
    events = db.execute("""SELECT e.*,t.kind,t.actor,t.target FROM task_audit e
                           JOIN tasks t ON t.id=e.task_id ORDER BY e.rowid""").fetchall()
    for event in events:
        # 进程若在 JSONL 写入之后、SQLite 确认之前退出，下次按同一事件 ID 查重。
        db.execute("UPDATE task_audit SET attempted=1 WHERE id=?", (event["id"],))
        db.commit()
        warning = admin_audit.write_admin_audit(
            event["actor"], event["kind"], event["target"], event["ok"], event["detail"],
            task_id=event["task_id"], event_id=event["id"], phase=event["phase"],
            timestamp=event["ts"], replay=bool(event["attempted"]), fail_closed=False)
        if warning:
            db.execute("UPDATE tasks SET audit_warning=? WHERE id=?", (warning, event["task_id"]))
        else:
            db.execute("DELETE FROM task_audit WHERE id=?", (event["id"],))
        db.commit()
        if warning:
            # 同次读取不反复尝试故障介质，后续查询继续投递。
            break


CODE_KINDS = {"index", "prepare", "clone"}


def _executor(kind):
    group = "code" if kind in CODE_KINDS else kind
    if group not in _workers:
        _workers[group] = ThreadPoolExecutor(max_workers=2 if group == "code" else 1, thread_name_prefix="admin-"+group)
    return _workers[group]


def _prune_history(db, cache):
    expired = """status IN ('success','failed') AND id NOT IN (SELECT task_id FROM task_audit)
                 AND (created < ? OR id NOT IN (SELECT id FROM tasks ORDER BY created DESC LIMIT 200))"""
    cutoff = (time.time() - 30 * 86400,)
    rows = db.execute("SELECT checkpoint FROM tasks WHERE " + expired, cutoff).fetchall()
    if not rows:
        return
    db.execute("DELETE FROM tasks WHERE " + expired, cutoff)
    db.commit()
    def run_ids(records):
        return {json.loads(r["checkpoint"]).get("run_id") for r in records if r["checkpoint"]}
    dropped = run_ids(rows) - run_ids(db.execute("SELECT checkpoint FROM tasks WHERE checkpoint IS NOT NULL"))
    for run_id in dropped:
        if isinstance(run_id,str) and len(run_id)==32 and all(c in "0123456789abcdef" for c in run_id):
            for suffix in (".json", ".log"):
                try:
                    os.remove(os.path.join(cache, "index", "runs", run_id+suffix))
                except FileNotFoundError:
                    pass
                except OSError as exc:
                    print("索引历史清理失败：%s" % exc, file=sys.stderr)


def _db_path():
    return os.path.join(code._cache_dir(code.load_code_config()), "admin-tasks.db")


def flush_for_audit():
    if os.path.isfile(_db_path()):
        with database():
            pass


@contextmanager
def database(path=None):
    path = path or _db_path()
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
            resumed = []
            for row in db.execute("SELECT id,kind,checkpoint FROM tasks WHERE status IN ('queued','running')").fetchall():
                if row["kind"] in CODE_KINDS and row["checkpoint"] and "worktree" in json.loads(row["checkpoint"]):
                    resumed.append(row)
                else:
                    _finish(db, row["id"], None, "服务重启，任务中断")
            db.commit()
            _initialized.add(path)
            for row in resumed:
                from admin_code_jobs import observe
                job = json.loads(row["checkpoint"])
                _executor(row["kind"]).submit(_execute, path, row["id"], lambda j=job: observe(j))
        # 临时 SQLite 写故障后仅重试终态提交，绝不重复执行维护操作。
        for task_id, (task_path, result, error) in list(_pending_finishes.items()):
            if task_path == path:
                _finish(db, task_id, result, error)
                db.commit()
                del _pending_finishes[task_id]
        _deliver(db)
        _prune_history(db, os.path.dirname(path))
        yield db


def record(row):
    data = dict(row)
    job = json.loads(data.pop("checkpoint") or "{}")
    data["target"] = json.loads(data["target"])
    data["result"] = json.loads(data["result"]) if data["result"] else None
    if job.get("worktree"):
        data["log"] = ("index/runs/"+job["run_id"]+".log" if job.get("run_id") else "index/"+job["name"]+".log")
    if data["kind"] == "clone" and data["status"] == "failed" and (job.get("stage")=="cloned" or job.get("worktree")):
        data["retry"] = {"mode":"prepare", "arguments":{k:v for k,v in data["target"].items()
                                                        if k in ("repo","env","branch","commit","index")}}
    return data


def lookup(task_id=None):
    with database() as db:
        if task_id:
            row = db.execute("SELECT * FROM tasks WHERE id=?", (task_id,)).fetchone()
            return record(row) if row else None
        return {"items": [record(r) for r in db.execute("SELECT * FROM tasks ORDER BY created DESC LIMIT 200")]}


def submit(kind, target, actor, run):
    key = json.dumps(target, ensure_ascii=False, sort_keys=True)
    path = _db_path()
    with database(path) as db:
        row = db.execute("""SELECT * FROM tasks WHERE kind=? AND target=? AND
            (status IN ('queued','running') OR kind='gc') ORDER BY created DESC LIMIT 1""", (kind,key)).fetchone()
        if row:
            return record(row)
        task_id = uuid.uuid4().hex
        db.execute("INSERT INTO tasks (id,kind,target,actor,created,status,result,error,audit_warning) VALUES (?,?,?,?,?,'queued',NULL,NULL,NULL)",
                   (task_id,kind,key,actor,time.time()))
        _event(db, task_id, "accepted", None, "提交任务")
        db.commit()
        try:
            _deliver(db)
            pending = db.execute("SELECT 1 FROM task_audit WHERE task_id=?", (task_id,)).fetchone()
            if pending and kind not in ("doctor", "gc"):
                raise admin_audit.AuditWriteError("无法写入管理审计，操作已拒绝")
            if pending:
                db.execute("UPDATE tasks SET audit_warning=coalesce(audit_warning,?) WHERE id=?",
                           ("审计事件等待投递", task_id))
                db.commit()
            response = record(db.execute("SELECT * FROM tasks WHERE id=?", (task_id,)).fetchone())
            def save_checkpoint(job):
                with database(path) as state:
                    state.execute("UPDATE tasks SET checkpoint=? WHERE id=?", (json.dumps(job),task_id))
            work = (lambda: run(save_checkpoint)) if kind in CODE_KINDS else run
            _executor(kind).submit(_execute, path, task_id, work)
        except Exception as exc:
            # 已提交的 queued 行尚未派发，必须形成失败终态，不能留作后续请求的复用目标。
            error = diag._mask_text(str(exc))[:1000] or "任务提交失败"
            _pending_finishes[task_id] = (path, None, error)
            _finish(db, task_id, None, error)
            db.commit()
            del _pending_finishes[task_id]
            raise
        return response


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
    with _lock:
        _pending_finishes[task_id] = (path, result, error)
        try:
            with database(path):
                pass
        except sqlite3.Error:
            # 下一次查询或任务提交时重试同一终态事务。
            pass
