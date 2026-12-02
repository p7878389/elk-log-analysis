import json
import os
import pathlib
import sys
import time
import threading
import sqlite3
import unittest
from types import SimpleNamespace
from concurrent.futures import ThreadPoolExecutor
from unittest.mock import patch

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1] / "scripts"))
import test_admin_batch1 as batch1
import admin_audit
import admin_gc
import admin_tasks


class MaintenanceTests(unittest.TestCase):
    setUp = batch1.AdminBatch1Tests.setUp
    tearDown = batch1.AdminBatch1Tests.tearDown
    req = batch1.AdminBatch1Tests.req

    def call(self, method, path, data=None):
        status, _, result = self.req(method, "/api/admin/" + path, self.admin_token,
                                    {"Origin": "http://127.0.0.1:%d" % self.port}, data)
        return status, result

    def member_version(self, name):
        rows = self.call("GET", "tokens")[1]["items"]
        return next(row["version"] for row in rows if row["name"] == name)

    def test_stale_permissions_and_rotation(self):
        _, new = self.call("POST", "tokens", {"name":"target","prod":True})
        version = self.member_version("target")
        self.assertEqual(self.call("PATCH","tokens/target",{"version":version,"prod":False})[0],200)
        self.assertEqual(self.call("PATCH","tokens/target",{"version":version,"prod":True,"code":False})[0],409)
        self.assertFalse(self.tokens_obj.lookup(new["token"])["prod"])
        version = self.member_version("target")
        with ThreadPoolExecutor(2) as pool:
            responses = list(pool.map(lambda _:self.call("PATCH","tokens/target",{"rotate":True,"version":version}),range(2)))
        self.assertEqual(sorted(s for s,_ in responses),[200,409])
        issued = next(r["token"] for s,r in responses if s == 200)
        self.assertIsNotNone(self.tokens_obj.lookup(issued))

    def test_rotation_replace_failure_has_one_terminal_event(self):
        _, new = self.call("POST","tokens",{"name":"rotation"})
        attrs = {"rotate":True,"version":self.member_version("rotation")}
        with patch("admin_members.os.replace",side_effect=OSError("replace failed")):
            self.assertEqual(self.call("PATCH","tokens/rotation",attrs)[0],503)
        self.assertIsNotNone(self.tokens_obj.lookup(new["token"]))
        events = admin_audit.read_admin_audit(action="token.rotate")["items"]
        self.assertEqual({r["phase"] for r in events},{"accepted","finished"})
        self.assertEqual(len({r["operation_id"] for r in events}),1)
        self.assertEqual([r["ok"] for r in events if r["phase"]=="finished"],[False])

    def test_failed_task_insert_does_not_publish_submission(self):
        with admin_tasks.database() as db:
            db.execute("CREATE TRIGGER deny_insert BEFORE INSERT ON tasks BEGIN SELECT RAISE(FAIL,'full'); END")
        self.assertEqual(self.call("POST","doctor",{})[0],503)
        self.assertEqual(admin_audit.read_admin_audit(action="doctor")["items"],[])

    def test_gc_log_error_does_not_reverse_deletion_result(self):
        stale = self.cache / "worktrees" / "log-test.stale-1"
        stale.mkdir(parents=True)
        os.utime(stale,(1,1))
        _, snap = self.call("POST","storage/gc",{"dry_run":True})
        with patch.object(admin_gc.code,"_gc_log",side_effect=OSError("log full")):
            _, task = self.call("POST","storage/gc",{"preview_id":snap["preview_id"],"names":[stale.name]})
            row = self.wait_task(task["id"])
        self.assertEqual(row["status"],"success")
        self.assertEqual(row["result"]["deleted"],[stale.name])
        self.assertEqual(row["result"]["failed"],[])
        self.assertIn("log full",str(row["result"]["warnings"]))

    def test_terminal_audit_failure_preserves_original_token(self):
        _, new = self.call("POST", "tokens", {"name":"atomic"})
        attrs = {"rotate":True, "version":self.member_version("atomic")}
        original_write = admin_audit.write_admin_audit
        def reject_success(*args, **kwargs):
            if kwargs.get("phase") == "finished" and args[3] is True:
                raise admin_audit.AuditWriteError("full")
            return original_write(*args, **kwargs)
        with patch.object(admin_audit, "write_admin_audit", side_effect=reject_success):
            self.assertEqual(self.call("PATCH","tokens/atomic",attrs)[0],503)
        self.assertIsNotNone(self.tokens_obj.lookup(new["token"]))
        self.assertEqual(self.member_version("atomic"),attrs["version"])

    def test_task_terminal_commit_failure_then_retry(self):
        entered, release = threading.Event(), threading.Event()
        def work(**kwargs):
            entered.set()
            release.wait(3)
            return {"rows":[]}
        path = self.cache / "admin-tasks.db"
        with patch.object(batch1.diag,"run_doctor",side_effect=work) as run:
            _, task = self.call("POST","doctor",{})
            self.assertTrue(entered.wait(1))
            try:
                with sqlite3.connect(path) as db:
                    db.execute("""CREATE TRIGGER fail_finish BEFORE UPDATE OF status ON tasks
                                  WHEN NEW.status='success' BEGIN SELECT RAISE(FAIL,'test write failure'); END""")
                release.set()
                admin_tasks._workers["doctor"].submit(lambda: None).result(timeout=3)
                with sqlite3.connect(path) as db:
                    self.assertEqual(db.execute("SELECT status FROM tasks WHERE id=?",(task["id"],)).fetchone()[0],"running")
                    db.execute("DROP TRIGGER fail_finish")
                self.assertFalse(any(e.get("phase")=="finished" for e in admin_audit.read_admin_audit(task_id=task["id"])["items"]))
                self.assertEqual(self.wait_task(task["id"])["status"],"success")
                events = admin_audit.read_admin_audit(task_id=task["id"])["items"]
                self.assertEqual(sorted(e["phase"] for e in events), ["accepted","finished"])
                run.assert_called_once()
            finally:
                release.set()

    def test_task_audit_delivery_replay(self):
        original_write = admin_audit.write_admin_audit
        def lost_ack(*args, **kwargs):
            original_write(*args, **kwargs)
            return "模拟日志落盘后确认丢失"
        with patch.object(admin_audit,"write_admin_audit",side_effect=lost_ack), \
             patch.object(batch1.diag,"run_doctor",return_value={"rows":[]}):
            _, task = self.call("POST","doctor",{})
            self.wait_task(task["id"])
        _, audit = self.call("GET","logs/audit?task_id="+task["id"])
        self.assertEqual(sorted(e["phase"] for e in audit["items"]),["accepted","finished"])
        self.assertEqual(len({e["id"] for e in audit["items"]}),2)

    def test_doctor_and_gc_share_worktree_lock(self):
        code = admin_gc.code
        cfg = code.load_code_config()
        root = self.cache / "worktrees"
        root.mkdir()
        original_lock = code._Lock
        original_du = code._du
        for first in ("doctor", "gc"):
            with self.subTest(first=first):
                wt = root / first
                wt.mkdir()
                (wt / ".git").touch()
                os.utime(wt / ".git", (1,1))
                os.utime(wt, (1,1))
                entered, release, waiting, built = (threading.Event() for _ in range(4))
                def lock(config, key):
                    if entered.is_set():
                        waiting.set()
                    return original_lock(config, key)
                def size(path):
                    if first == "gc" and threading.current_thread().name.startswith("gc-review"):
                        entered.set()
                        release.wait(3)
                    return original_du(path)
                def index_state(*args):
                    return {"state":"building" if built.is_set() else "failed","log":None}
                def start(*args):
                    if first == "doctor":
                        entered.set()
                        release.wait(3)
                    built.set()
                    return 123
                def git(path, *args, **kwargs):
                    return SimpleNamespace(returncode=0, stdout="sha" if "HEAD" in args else "",stderr="")
                with patch.object(code,"_Lock",side_effect=lock), patch.object(code,"start_index",side_effect=start), \
                     patch.object(code,"git",side_effect=git), patch.object(code,"_du",side_effect=size), \
                     patch.object(code,"index_state",side_effect=index_state), patch.object(code,"op_gc",return_value=""), \
                     patch.object(code,"list_repos",return_value=[]), \
                     ThreadPoolExecutor(1,thread_name_prefix="gc-review") as gc_pool, ThreadPoolExecutor(1) as doctor_pool:
                    snap = admin_gc.preview("martin",{})
                    _, execute = admin_gc.confirmed("martin",{"preview_id":snap["preview_id"],"names":[first]})
                    def doctor():
                        batch1.diag.check_cache(batch1.diag.Report(True),{"ccfg":cfg})
                    first_job = doctor_pool.submit(doctor) if first == "doctor" else gc_pool.submit(execute)
                    try:
                        self.assertTrue(entered.wait(2))
                        second = gc_pool.submit(execute) if first == "doctor" else doctor_pool.submit(doctor)
                        self.assertTrue(waiting.wait(1), "并发操作没有竞争相同工作树锁")
                        self.assertFalse(second.done())
                    finally:
                        release.set()
                    first_job.result()
                    second.result()
                self.assertEqual(built.is_set(),first == "doctor")
                self.assertEqual(wt.exists(),first == "doctor")
                if wt.exists():
                    (wt / ".git").unlink()
                    wt.rmdir()

    def test_storage_snapshot_and_guarded_manual_removal(self):
        root = self.cache / "worktrees"
        old = root / "single.stale-1"
        old.mkdir(parents=True)
        outside = self.cache / "outside"
        outside.mkdir()
        (root / "alias").symlink_to(outside, target_is_directory=True)
        for _ in range(100):
            status, snap = self.call("GET","storage")
            self.assertEqual(status,200)
            if snap["data"] is not None:
                break
            time.sleep(.02)
        items = snap["data"]["worktrees"]
        self.assertEqual([item["name"] for item in items],[old.name])
        body = {"name":old.name,"version":items[0]["version"]}
        self.assertEqual(self.call("DELETE","storage/worktree",dict(body,name="../outside"))[0],400)
        lease = self.cache / "lease" / "single.stamp"
        lease.parent.mkdir(exist_ok=True)
        lease.touch()
        self.assertEqual(self.call("DELETE","storage/worktree",body)[0],409)
        lease.unlink()
        self.assertEqual(self.call("DELETE","storage/worktree",dict(body,version="stale"))[0],409)
        self.assertEqual(self.call("DELETE","storage/worktree",body)[0],200)
        self.assertFalse(old.exists())
        self.assertTrue(outside.exists())
        self.assertTrue(any(e["ok"] for e in self.call("GET","logs/audit?action=storage.delete")[1]["items"]))

    def test_members(self):
        with ThreadPoolExecutor(2) as pool:
            created = list(pool.map(lambda name: self.call("POST", "tokens", {"name": name}), ["a", "b"]))
        self.assertEqual([s for s, _ in created], [200, 200])
        self.assertEqual(set(created[0][1]["clients"]), {"Claude Code", "Codex", "Gemini CLI", "Antigravity", "CC Switch", "Cursor"})
        if os.name != "nt":
            self.assertEqual(self.tokens_path.stat().st_mode & 0o777, 0o600)
        plain = created[0][1]["token"]
        self.assertIsNotNone(self.tokens_obj.lookup(plain))
        self.assertNotIn(plain, self.tokens_path.read_text())
        self.assertEqual(self.call("PATCH", "tokens/martin", {"admin": False, "version": self.member_version("martin")})[0], 409)
        self.assertEqual(self.call("PATCH", "tokens/a", {"rotate": True, "version": self.member_version("a")})[0], 200)
        self.assertIsNone(self.tokens_obj.lookup(plain))
        self.assertEqual(self.call("DELETE", "tokens/a")[0], 200)
        members = self.call("GET", "tokens")[1]["items"]
        self.assertEqual({m["name"] for m in members}, {"martin", "bob", "off", "b"})
        self.assertTrue(next(m for m in members if m["name"] == "off")["disabled"])
        member_b = next(m for m in members if m["name"] == "b")
        self.assertEqual(len(member_b["sha256"]), 64)
        self.assertTrue(member_b["sha256"].startswith(member_b["fingerprint"]))
        audit = self.call("GET", "logs/audit")[1]["items"]
        self.assertTrue(any(not r["ok"] for r in audit))
        self.assertNotIn(plain, json.dumps(audit))

    def test_audit_failure_and_readonly_sources(self):
        original = self.tokens_path.read_bytes()
        with patch.object(admin_audit, "write_admin_audit", side_effect=admin_audit.AuditWriteError()):
            self.assertEqual(self.call("POST", "tokens", {"name":"blocked"})[0], 503)
        self.assertEqual(original, self.tokens_path.read_bytes())
        with patch.object(os, "access", return_value=False):
            status, result = self.call("POST", "tokens", {"name":"manual"})
        self.assertEqual(status, 200)
        self.assertFalse(result["applied"])
        self.assertEqual(result["snippet"]["sha256"], batch1.http.sha256(result["token"]))
        self.assertEqual(original, self.tokens_path.read_bytes())
        legacy = self.tokens_path.with_name("legacy.json")
        legacy.write_text(json.dumps([{"name":"legacy","token":"old-secret","admin":True}]))
        self.tokens_obj.legacy = str(legacy)
        self.assertTrue(self.tokens_obj.lookup("old-secret")["admin"])
        self.assertEqual(self.call("DELETE", "tokens/legacy")[0],409)
        self.assertNotIn("old-secret",json.dumps(self.call("GET","tokens")[1]))
        status, snippet = self.call("PATCH","tokens/legacy",{"snippet_only":True,"admin":False,"version":self.member_version("legacy")})
        self.assertEqual(status,200)
        self.assertFalse(snippet["applied"])
        self.assertFalse(snippet["snippet"]["admin"])
        self.assertTrue(self.tokens_obj.lookup("old-secret")["admin"])

    def test_concurrent_revoke_and_permissions(self):
        _, new = self.call("POST", "tokens", {"name":"other","admin":True})
        origin = {"Origin":"http://127.0.0.1:%d" % self.port}
        versions = {name:self.member_version(name) for name in ("other","martin")}
        def demote(pair):
            token, target = pair
            return self.req("PATCH","/api/admin/tokens/"+target,token,origin,{"admin":False,"version":versions[target]})[0]
        with ThreadPoolExecutor(2) as pool:
            outcomes = list(pool.map(demote, [(self.admin_token,"other"),(new["token"],"martin")]))
        self.assertEqual(sorted(outcomes), [200,403])
        self.assertEqual(sum(u["admin"] for u in self.tokens_obj.items),1)
        self.assertEqual(self.req("GET","/api/admin/tasks",self.user_token)[0],403)
        self.assertEqual(self.req("POST","/api/admin/doctor",self.user_token,origin,{})[0],403)

    def test_task_dedup_recovery_and_failed_retry(self):
        entered, release = threading.Event(), threading.Event()
        def run(**kwargs):
            entered.set()
            release.wait(3)
            raise RuntimeError("模拟诊断失败")
        with patch.object(batch1.diag,"run_doctor",side_effect=run):
            _, first = self.call("POST","doctor",{})
            self.assertTrue(entered.wait(1))
            _, again = self.call("POST","doctor",{})
            self.assertEqual(first["id"], again["id"])
            release.set()
            self.assertEqual(self.wait_task(first["id"])["status"],"failed")
        with patch.object(batch1.diag,"run_doctor",return_value={"rows":[]}):
            _, retry = self.call("POST","doctor",{})
            self.assertNotEqual(first["id"], retry["id"])
            self.assertEqual(self.wait_task(retry["id"])["status"],"success")
        path = str(self.cache / "admin-tasks.db")
        with sqlite3.connect(path) as db:
            db.execute("UPDATE tasks SET status='running' WHERE id=?",(first["id"],))
        admin_tasks._initialized.discard(path)
        restored = self.call("GET","tasks/"+first["id"])[1]
        self.assertIn("中断",restored["error"])
        recovered = admin_audit.read_admin_audit(task_id=first["id"])["items"]
        self.assertEqual(sum(r.get("detail")=="服务重启，任务中断" and r["ok"] is False for r in recovered),1)
        self.assertEqual(self.call("GET","tasks/"+retry["id"])[1]["status"],"success")

    def wait_task(self, task_id):
        for _ in range(100):
            row = self.call("GET","tasks/"+task_id)[1]
            if row["status"] in ("success","failed"):
                return row
            time.sleep(.02)
        self.fail("任务未完成")

    def test_preview_expiry_and_gc_audit_warning(self):
        root = self.cache / "worktrees"
        root.mkdir()
        stale = root / "expired.stale-1"
        stale.mkdir()
        os.utime(stale,(1,1))
        _, snap = self.call("POST","storage/gc",{"dry_run":True})
        data = {"preview_id":snap["preview_id"],"names":[stale.name]}
        with patch.object(admin_gc.time,"monotonic",return_value=time.monotonic()+601):
            self.assertEqual(self.call("POST","storage/gc",data)[0],409)
        with patch.object(admin_audit,"write_admin_audit",return_value="审计磁盘不可用"):
            status,row = self.call("POST","storage/gc",data)
            self.assertEqual(status,202)
            self.assertEqual(self.wait_task(row["id"])["audit_warning"],"审计磁盘不可用")
        self.assertFalse(stale.exists())

    def test_preview_rechecks_identity_and_running_index(self):
        root = self.cache / "worktrees"
        root.mkdir()
        names = ["replaced.stale-1", "building.stale-1"]
        for name in names:
            (root / name).mkdir()
            os.utime(root / name, (1,1))
        _, snap = self.call("POST", "storage/gc", {"dry_run":True})
        (root / names[0]).rename(self.cache / "old")
        (root / names[0]).mkdir()
        os.utime(root / names[0], (1,1))
        index = self.cache / "index" / "building.json"
        index.parent.mkdir(exist_ok=True)
        index.write_text(json.dumps({"pid":os.getpid()}))
        os.utime(index,(1,1))
        with patch.object(admin_gc.code, "_alive", side_effect=lambda pid: pid == os.getpid()):
            _, task = self.call("POST","storage/gc",{"preview_id":snap["preview_id"],"names":names})
            result = self.wait_task(task["id"])["result"]
        self.assertEqual(sorted(r["name"] for r in result["skipped"]), sorted(names))
        self.assertEqual(result["deleted"],[])
        self.assertTrue(all((root/n).exists() for n in names))

    def test_gitlab_sources_http(self):
        draft = {"name":"sample", "url":"https://gitlab.example", "groups":"team", "token":"private-123"}
        status, saved = self.call("POST", "gitlab/sources", draft)
        self.assertEqual(status, 200, saved)
        self.assertNotIn("token", saved)
        status, listing = self.call("GET", "gitlab/sources")
        self.assertEqual(listing["items"][0]["id"], saved["id"])
        self.assertNotIn(draft["token"], str(listing))
        with patch("repo_sync.check_login"), patch("repo_sync.list_projects", return_value=[{"path_with_namespace":"team/app"}]):
            status, preview = self.call("POST", "gitlab/sources/test", dict(saved, token=""))
            self.assertEqual((status, preview), (200, {"total":1, "projects":["team/app"]}))
        with patch("repo_sync.run_sync", return_value={"total":1,"updated":1}) as run:
            status, task = self.call("POST","repos/sync",{"source_id":saved["id"]})
            self.assertEqual(status, 202)
            self.assertEqual(self.wait_task(task["id"])["result"]["updated"], 1)
            self.assertEqual(run.call_args.args[0]["auth"]["token"], draft["token"])
        self.assertEqual(self.call("DELETE", "gitlab/sources", {"id":saved["id"]})[0], 200)
        self.assertEqual(self.call("GET", "gitlab/sources")[1]["items"], [])

    def test_sync_and_doctor_options(self):
        with patch.object(batch1.http.mcp.repo_sync,"load_sync_config",return_value={"enabled":True}), \
             patch.object(batch1.http.mcp.repo_sync,"run_sync",return_value={"total":2,"updated":2,"started":"today"}) as run:
            status, task = self.call("POST","repos/sync",{})
            self.assertEqual(status,202)
            self.assertEqual(self.wait_task(task["id"])["result"]["updated"],2)
            run.assert_called_once()
        self.assertEqual(self.call("POST","doctor",{"fix":"true"})[0],400)
        _, generated = self.call("POST","tokens",{"name":"no-prod","admin":True})
        st, _, _ = self.req("POST","/api/admin/doctor",generated["token"],
                            {"Origin":"http://127.0.0.1:%d"%self.port},{"confirm_production":True})
        self.assertEqual(st,403)

    def test_gc_confirmation_and_recheck(self):
        root = self.cache / "worktrees"
        root.mkdir()
        def old(name):
            path = root / name
            path.mkdir()
            past = time.time() - 20 * 86400
            os.utime(path, (past, past))
        old("obsolete.stale-1")
        old("busy.stale-1")
        status, preview = self.call("POST", "storage/gc", {"dry_run": True})
        self.assertEqual(status, 200)
        old("new.stale-1")
        lease = self.cache / "lease" / "busy.stamp"
        lease.parent.mkdir(exist_ok=True)
        lease.touch()
        body = {"preview_id": preview["preview_id"], "names": ["new.stale-1"]}
        self.assertEqual(self.call("POST", "storage/gc", body)[0], 400)
        body["names"] = ["busy.stale-1", "obsolete.stale-1"]
        status, task = self.call("POST", "storage/gc", body)
        self.assertEqual(status, 202)
        for _ in range(100):
            record = self.call("GET", "tasks/" + task["id"])[1]
            if record["status"] in ("success", "failed"):
                break
            time.sleep(.02)
        self.assertEqual(record["status"], "success", record)
        self.assertTrue(lease.exists())
        self.assertEqual(sorted(p.name for p in root.iterdir()), ["busy.stale-1", "new.stale-1"])
        self.assertTrue(any(r.get("task_id") == task["id"] for r in self.call("GET","logs/audit")[1]["items"]))

if __name__ == "__main__":
    unittest.main()
