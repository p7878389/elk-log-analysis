from functools import partial
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
import json
import os
import sqlite3
import subprocess
import sys
import time
from pathlib import Path
import threading
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import test_admin_batch1 as fixture
import admin_tasks
import admin_code_jobs as jobs
import code_core as code


class WorkbenchTests(unittest.TestCase):
    setUp = fixture.AdminBatch1Tests.setUp
    tearDown = fixture.AdminBatch1Tests.tearDown
    req = fixture.AdminBatch1Tests.req

    def post(self, path, data, token=None):
        return self.req("POST", "/api/admin/" + path, token or self.admin_token,
                        {"Origin":"http://127.0.0.1:%d" % self.port}, data)[::2]

    def tool(self, name, args, token=None):
        return self.post("tool", {"name":name, "arguments":args}, token)

    def test_read_only_contract(self):
        for name,args in [("elk_doctor",{"fix":True}),("code_repos",{"sync":True}),
                          ("code_locate",{"stack":"x","prepare":True}),("elk_search",{"size":"4"})]:
            self.assertEqual(self.tool(name,args)[0],400)
        self.assertEqual(self.tool("elk_trace",{"env":"prod","trace_id":"x"})[0],403)
        self.assertEqual(self.tool("elk_envs",{})[0],200)

    def test_trace_rows_mask_and_no_stack_in_audit(self):
        env = fixture.admin_overview.core.get_env(fixture.admin_overview.core.load_config(),"test")
        env["mask"] = True
        stack = "java.lang.Exception: 13812345678\n at sample.App.run(App.java:2)"
        with patch.object(fixture.admin_overview.core,"search_result",return_value={
                "env":env,"index":"logs","total":1,"took":2,"notes":[],
                "hits":[{"_source":{"host":{"name":"orders-1"},"traceId":"test-id","message":"error","stack_trace":stack}}] }):
            status, result = self.tool("elk_trace",{"env":"test","trace_id":"test-id","related":"off"})
        self.assertEqual(status,200)
        self.assertEqual(result["rows"][0]["host"],"orders-1")
        self.assertNotIn("13812345678",json.dumps(result))
        self.assertNotIn("App.java",Path(fixture.diag.log_path()).read_text())

    def sample_repo(self):
        root = self.cache.parent / "repos"
        repo = root / "orders"
        repo.mkdir(parents=True)
        env = patch.dict(os.environ, {"ELK_CODE_ROOT":str(root),"ELK_CODE_SERVICE_MAP":'{"orders":"orders"}'})
        env.start()
        self.addCleanup(env.stop)
        def git(*args):
            return subprocess.check_output(["git","-C",str(repo),*args], text=True).strip()
        git("init","-q")
        src = repo / "sample" / "App.java"
        src.parent.mkdir()
        src.write_text("package sample;\nclass App {}\n")
        git("add",".")
        git("-c","user.name=Test","-c","user.email=test@example.invalid","-c","commit.gpgsign=false","commit","-qm","fixture")
        git("update-ref","refs/remotes/origin/beta","HEAD")
        return git("rev-parse","HEAD")

    def wait_job(self, job_id):
        for _ in range(100):
            job = admin_tasks.lookup(job_id)
            if job["status"] in ("success","failed"):
                return job
            time.sleep(.05)
        self.fail("任务未返回终态")

    def test_locate_exact_index_and_restore(self):
        commit = self.sample_repo()
        with patch.object(code,"fetch",side_effect=AssertionError("只读定位不能 fetch")):
            status, located = self.tool("code_locate",{"env":"test","repo":"orders","stack":" at sample.App.run(App.java:2)"})
        self.assertEqual(status,200,located)
        self.assertEqual(located["commit"],commit)
        self.assertIn("class App",located["text"])
        entered, release = threading.Event(),threading.Event()
        def launch(cfg, job, force):
            state = dict(job, status="running", pid=12345)
            metadata = jobs.runner.run_path(cfg["cache"],job["run_id"],".json")
            jobs.runner.write_json(metadata,state)
            entered.set()
            def finish():
                release.wait(3)
                jobs.runner.write_json(metadata,dict(state,status="success"))
            threading.Thread(target=finish,daemon=True).start()
        target = {"repo":"orders","env":"test","commit":commit,"branch":"beta","index":True}
        with patch.object(jobs.runner,"launch",side_effect=launch) as launches, \
             patch.object(code,"_alive",return_value=True):
            try:
                status, task = self.post("code/prepare",target)
                self.assertEqual(status,202,task)
                self.assertTrue(entered.wait(2))
                self.assertEqual(admin_tasks.lookup(task["id"])["status"],"running")
                self.assertEqual(self.post("code/prepare",target)[1]["id"], task["id"])
            finally:
                release.set()
            done = self.wait_job(task["id"])
            self.assertEqual(done["status"],"success",done)
            self.assertEqual(done["result"]["commit"],commit)
            dbpath = self.cache / "admin-tasks.db"
            with sqlite3.connect(str(dbpath)) as db:
                db.execute("UPDATE tasks SET status='running',result=NULL WHERE id=?",(task["id"],))
            admin_tasks._initialized.discard(str(dbpath))
            self.assertEqual(self.wait_job(task["id"])["status"],"success")
            launches.assert_called_once()

    def test_failed_index_exposes_its_log(self):
        self.sample_repo()
        with patch.object(code,"gitnexus_argv",return_value=[__import__("sys").executable,"-c","print('fixture failure');raise SystemExit(1)"]), \
             patch.object(code,"_gitnexus_env",return_value=dict(os.environ)):
            _, task = self.post("code/prepare",{"env":"test","repo":"orders"})
            done = self.wait_job(task["id"])
            self.assertEqual(done["status"],"failed")
            status, _, log = self.req("GET","/api/admin/logs/file?name="+done["log"],self.admin_token)
            self.assertEqual(status,200)
            self.assertIn("fixture failure",log["lines"])

    def test_clone_checkpoint_selects_prepare_after_failure(self):
        self.sample_repo()
        with patch.dict(os.environ,{"ELK_GITLAB_URL":"https://git.test"}), \
             patch.object(code,"clone_manual",return_value=("orders","local")) as clone, \
             patch.object(code,"resolve_commit",side_effect=RuntimeError("preparation failed")):
            _,task = self.post("repos/clone",{"git_url":"https://git.test/g/orders.git","access_token":"temporary","env":"test","index":False})
            failed = self.wait_job(task["id"])
        self.assertEqual(failed["retry"]["mode"],"prepare")
        self.assertNotIn("git_url",failed["retry"]["arguments"])
        _, retry = self.post("code/prepare",failed["retry"]["arguments"])
        self.assertEqual(self.wait_job(retry["id"])["status"],"success")
        clone.assert_called_once()

    def test_relative_trace_window_frozen_at_audit_time(self):
        from datetime import datetime, timezone
        with patch.object(fixture.diag,"datetime",wraps=datetime) as clock:
            clock.now.return_value = datetime(2025,5,20,10,0,tzinfo=timezone.utc)
            fixture.diag.log_call("elk_trace",{"env":"test","trace_id":"trace-abc","since":"2h","until":"now"},True,0)
        row = json.loads(Path(fixture.diag.log_path()).read_text().splitlines()[-1])
        self.assertEqual(row["ref_window"],{"since":"2025-05-20T08:00:00.000Z","until":"2025-05-20T10:00:00.000Z"})

    def test_service_exits_immediately_after_spawning_index(self):
        import sys
        self.sample_repo()
        _, prep = self.post("code/prepare",{"env":"test","repo":"orders","index":False})
        name = self.wait_job(prep["id"])["result"]["name"]
        # 父服务在启动独立进程后直接退出；不会有机会读取或写回子进程 PID。
        script = r"""
import os, sys, time
from unittest.mock import patch
import admin_tasks, admin_code_jobs as jobs, code_core as code
cfg = code.load_code_config()
name = sys.argv[1]
real_launch = jobs.runner.launch
def crash(cfg, job, force):
    cmd = [sys.executable, "-c", "import json,os; print('built once'); os.makedirs('.gitnexus',exist_ok=True); json.dump({'lastCommit':%r},open('.gitnexus/meta.json','w'))" % job["commit"]]
    with patch.object(code, "gitnexus_argv", return_value=cmd), patch.object(code,"_gitnexus_env",return_value=dict(os.environ)):
        real_launch(cfg,job,force)
    os._exit(31)
jobs.runner.launch = crash
admin_tasks.submit("index",{"name":name},"martin",lambda save:jobs.build_index(cfg,name,save,force=True))
time.sleep(10)
"""
        env = dict(os.environ, PYTHONPATH=str(Path(code.__file__).parent))
        child = subprocess.run([sys.executable,"-c",script,name],env=env,timeout=15)
        self.assertEqual(child.returncode,31)
        dbpath = self.cache / "admin-tasks.db"
        with sqlite3.connect(str(dbpath)) as db:
            task_id, checkpoint = db.execute("SELECT id,checkpoint FROM tasks WHERE kind='index'").fetchone()
        self.assertIsNone(json.loads(checkpoint)["pid"])
        admin_tasks._initialized.discard(str(dbpath))
        job = self.wait_job(task_id)
        self.assertEqual(job["status"],"success",job)
        _, _, log = self.req("GET","/api/admin/logs/file?name="+job["log"],self.admin_token)
        self.assertEqual(log["lines"].count("built once"),1)
        _, _, audit = self.req("GET","/api/admin/logs/audit?task_id="+task_id,self.admin_token)
        self.assertEqual([r["ok"] for r in audit["items"] if r["phase"]=="finished"],[True])

    def test_deployment_alignment_uses_older_commit(self):
        deployed = self.sample_repo()
        repo = self.cache.parent / "repos" / "orders"
        deployed_at = int(code.git(str(repo),"show","-s","--format=%ct",deployed).strip())
        src = repo / "sample/App.java"
        src.write_text("package sample;\nclass NewVersion {}\n")
        with patch.dict(os.environ,{"GIT_COMMITTER_DATE":"@%d +0000" % (deployed_at+3600)}):
            subprocess.check_call(["git","-C",str(repo),"-c","user.name=Test","-c","user.email=test@example.invalid",
                                   "-c","commit.gpgsign=false","commit","-qam","later version"])
        code.git(str(repo),"update-ref","refs/remotes/origin/beta","HEAD")
        with patch.object(code,"deploy_time",return_value=(deployed_at+1,"测试部署时间")):
            status, located = self.tool("code_locate",{"env":"test","repo":"orders","host":"orders-6f8b9c7d9-x9k2p",
                                                       "stack":" at sample.App.run(App.java:2)"})
        self.assertEqual(status,200,located)
        self.assertEqual(located["commit"],deployed)
        self.assertIn("class App",located["text"])
        self.assertNotIn("class NewVersion",located["text"])

    def test_clone_from_configured_gitlab_fixture(self):
        sha = self.sample_repo()
        origin = self.cache.parent / "origin"
        origin.mkdir()
        repo = self.cache.parent / "repos" / "orders"
        subprocess.check_call(["git","-C",str(repo),"branch","beta",sha])
        remote = origin / "copy.git"
        subprocess.check_call(["git","clone","--bare","-q",str(repo),str(remote)])
        subprocess.check_call(["git","-C",str(remote),"update-server-info"])
        token = "one-use-test-secret"
        class GitFixture(SimpleHTTPRequestHandler):
            def do_GET(self):
                if self.headers.get("PRIVATE-TOKEN") != token:
                    self.send_error(403)
                    return
                super().do_GET()

            def log_message(self,*args):
                pass

        with ThreadingHTTPServer(("127.0.0.1",0),partial(GitFixture,directory=str(origin))) as upstream:
            thread = threading.Thread(target=upstream.serve_forever,daemon=True)
            thread.start()
            base = "http://127.0.0.1:%d" % upstream.server_port
            try:
                with patch.dict(os.environ,{"ELK_GITLAB_URL":base}):
                    status, task = self.post("repos/clone",{"env":"test","git_url":base+"/copy.git",
                                            "access_token":token,"branch":"beta","index":False})
                    self.assertEqual(status,202,task)
                    result = self.wait_job(task["id"])
                    self.assertEqual(result["status"],"success",result)
                    self.assertEqual(result["result"]["commit"],sha)
            finally:
                upstream.shutdown()
                thread.join()
        config = (repo.parent/"copy"/".git"/"config").read_text()
        self.assertNotIn(token,config)
        for f in self.cache.glob("admin*"):
            if f.is_file():
                self.assertNotIn(token.encode(),f.read_bytes())

    def test_production_confirmation_precedes_query_and_forces_mask(self):
        def response(env,*args,**kwargs):
            return {"env":dict(env,mask=False),"notes":[],"index":"prod-logs","took":1,"total":1,
                    "hits":[{"_source":{"message":"patient 13812345678"}}]}
        with patch.object(fixture.admin_overview.core,"search_result",side_effect=response) as query:
            status, _ = self.tool("elk_search",{"env":"prod"})
            self.assertEqual(status,403)
            query.assert_not_called()
            status, report = self.tool("elk_search",{"env":"prod","confirm_production":True,"json":True})
            self.assertEqual(status,200)
            self.assertNotIn("13812345678",json.dumps(report))
            self.assertIn("138****5678",json.dumps(report))

    def test_index_terminal_marker_belongs_to_this_run(self):
        log = self.cache / "index-attempts.log"
        log.write_text("Repository indexed successfully\n")
        offset = log.stat().st_size
        with log.open("a") as stream:
            stream.write("current attempt failed\n")
        self.assertFalse(code._log_succeeded(str(log), offset))
        with log.open("a") as stream:
            stream.write("  Already up to date\n")
        self.assertTrue(code._log_succeeded(str(log), offset))

    def test_upgrade_batch2_task_database(self):
        dbpath = self.cache / "admin-tasks.db"
        with sqlite3.connect(str(dbpath)) as db:
            db.execute("""CREATE TABLE tasks (id TEXT PRIMARY KEY,kind TEXT,target TEXT,actor TEXT,
                       created REAL,status TEXT,result TEXT,error TEXT,audit_warning TEXT)""")
            db.execute("INSERT INTO tasks VALUES ('old','doctor','{}','martin',?,'success','{}',NULL,NULL)",(time.time(),))
        self.assertEqual(admin_tasks.lookup("old")["status"],"success")
        with sqlite3.connect(str(dbpath)) as db:
            self.assertIn("checkpoint",[col[1] for col in db.execute("PRAGMA table_info(tasks)")])

    def test_credential_and_permission_boundaries(self):
        member = self.req("POST","/api/admin/tokens",self.admin_token,{"Origin":"http://127.0.0.1:%d"%self.port},
                          {"name":"limited","admin":True,"code":False,"prod":False})[2]["token"]
        for endpoint in ("storage/index","repos/clone","code/prepare"):
            self.assertEqual(self.post(endpoint,{},member)[0],403)
        self.assertEqual(self.tool("elk_trace",{"env":"prod","trace_id":"x","confirm_production":True},member)[0],403)
        with patch.dict(os.environ,{"ELK_GITLAB_URL":"https://git.example.invalid"}):
            self.assertEqual(self.post("repos/clone",{"env":"test","git_url":"https://elsewhere.invalid/example.git","access_token":"secret-test"})[0],400)
            with patch.object(code,"clone_manual",side_effect=RuntimeError("secret-test")):
                status,task = self.post("repos/clone",{"env":"test","git_url":"https://git.example.invalid/g/p.git","access_token":"secret-test"})
                self.assertEqual(status,202, task)
                failed = self.wait_job(task["id"])
                self.assertEqual(failed["status"],"failed")
                self.assertNotIn("secret-test",json.dumps(failed))
        for path in self.cache.glob("admin*"):
            if path.is_file():
                self.assertNotIn(b"secret-test",path.read_bytes())


if __name__ == "__main__":
    unittest.main()
