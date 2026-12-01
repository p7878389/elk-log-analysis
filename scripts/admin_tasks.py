"""单实例维护任务。状态和审计事件先在同一事务提交，再投递 JSONL。"""
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing, contextmanager
from datetime import datetime
import json
import os
import sqlite3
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
            for row in db.execute("SELECT id FROM tasks WHERE status IN ('queued','running')").fetchall():
                _finish(db, row["id"], None, "服务重启，任务中断")
            db.commit()
            _initialized.add(path)
        # 临时 SQLite 写故障后仅重试终态提交，绝不重复执行维护操作。
        for task_id, (task_path, result, error) in list(_pending_finishes.items()):
            if task_path == path:
                _finish(db, task_id, result, error)
                db.commit()
                del _pending_finishes[task_id]
        _deliver(db)
        db.execute("""DELETE FROM tasks WHERE status IN ('success','failed')
            AND id NOT IN (SELECT task_id FROM task_audit) AND
            (created < ? OR id NOT IN (SELECT id FROM tasks ORDER BY created DESC LIMIT 200))""",
                   (time.time()-30*86400,))
        yield db


def record(row):
    data = dict(row)
    data["target"] = json.loads(data["target"])
    data["result"] = json.loads(data["result"]) if data["result"] else None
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
        db.execute("INSERT INTO tasks VALUES (?,?,?,?,?,'queued',NULL,NULL,NULL)",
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
            if kind not in _workers:
                _workers[kind] = ThreadPoolExecutor(max_workers=1, thread_name_prefix="admin-"+kind)
            _workers[kind].submit(_execute, path, task_id, run)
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
