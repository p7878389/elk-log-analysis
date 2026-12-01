"""Admin console security, concurrency, GC, recovery, and workbench regression tests."""
from http.server import BaseHTTPRequestHandler, HTTPServer
import json
import os
import pathlib
import socket
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from types import SimpleNamespace
from unittest.mock import patch

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1] / "scripts"))
import test_admin_batch1 as batch1
import test_admin_batch3 as batch3
import admin_audit
import admin_auth
import admin_code_jobs
import admin_logs
import admin_overview
import admin_storage
import admin_tasks
import code_core as code
import diag
import elk_core as core
import gitnexus_index_runner as runner
import mcp_http as http


class AuditSnapshotTests(unittest.TestCase):
    def test_rotation_during_query_preserves_filtered_page(self):
        loads = json.loads
        appended = False

        def parse(line):
            nonlocal appended
            if not appended:
                self.assertFalse(admin_audit._AUDIT_LOCK.locked())
                admin_audit.write_admin_audit("alice", "edit", "later", True)
                appended = True
            return loads(line)

        with tempfile.TemporaryDirectory() as tmp, patch.object(
            admin_audit, "admin_audit_path", return_value=os.path.join(tmp, "audit")
        ), patch.object(admin_audit, "AUDIT_LOG_MAX", 0):
            for actor, target in [("alice", "first"), ("bob", "ignored"), ("alice", "second")]:
                admin_audit.write_admin_audit(actor, "edit", target, True, timestamp="2099-01-01T00:00:00")
            with patch.object(admin_audit.json, "loads", side_effect=parse):
                page = admin_audit.read_admin_audit(actor="alice", page=2, page_size=1)
            self.assertEqual(page["total"], 2)
            self.assertEqual([row["target"] for row in page["items"]], ["second"])
            self.assertEqual(page["coverage"]["status"], "partial")
            self.assertEqual(admin_audit.read_admin_audit(actor="alice")["total"], 3)


class SecurityAndAuthRegressionTests(unittest.TestCase):
    setUp = batch1.AdminBatch1Tests.setUp
    tearDown = batch1.AdminBatch1Tests.tearDown
    req = batch1.AdminBatch1Tests.req

    def origin_headers(self):
        return {"Origin": "http://127.0.0.1:%d" % self.port}

    def test_gitnexus_proxy_rejects_batch_array_and_invalid_params(self):
        upstream_hits = []

        class Peer(BaseHTTPRequestHandler):
            def do_POST(peer):
                upstream_hits.append(peer.path)
                peer.rfile.read(int(peer.headers.get("Content-Length") or 0))
                peer.send_response(200)
                peer.send_header("Content-Type", "application/json")
                peer.send_header("Content-Length", "2")
                peer.end_headers()
                peer.wfile.write(b"{}")

            def log_message(peer, *args):
                pass

        with HTTPServer(("127.0.0.1", 0), Peer) as upstream:
            worker = threading.Thread(target=upstream.serve_forever, daemon=True)
            worker.start()
            try:
                with patch.object(http, "GITNEXUS", True), patch.object(http, "GN_PORT", upstream.server_port):
                    # 1) JSON-RPC batch array trying to smuggle GN_BLOCKED "rename"
                    st, _, body = self.req(
                        "POST", http.GN_PREFIX + "/mcp", self.user_token,
                        body=[{"jsonrpc": "2.0", "id": 1, "method": "tools/call",
                               "params": {"name": "rename", "arguments": {}}}],
                    )
                    self.assertEqual(st, 400)
                    self.assertEqual(body["error"]["code"], -32600)

                    # 2) params is list instead of dict
                    st, _, body = self.req(
                        "POST", http.GN_PREFIX + "/mcp", self.user_token,
                        body={"jsonrpc": "2.0", "id": 2, "method": "tools/call", "params": ["rename"]},
                    )
                    self.assertEqual(st, 400)
                    self.assertEqual(body["error"]["code"], -32602)

                    # 3) params missing valid non-empty tool name
                    st, _, body = self.req(
                        "POST", http.GN_PREFIX + "/mcp", self.user_token,
                        body={"jsonrpc": "2.0", "id": 3, "method": "tools/call", "params": {"name": ""}},
                    )
                    self.assertEqual(st, 400)
                    self.assertEqual(body["error"]["code"], -32602)

                    self.assertEqual(upstream_hits, [])
            finally:
                upstream.shutdown()
                worker.join(timeout=3)

    def test_admin_delegation_cap_for_prod_and_code(self):
        st, _, created = self.req(
            "POST", "/api/admin/tokens", self.admin_token, self.origin_headers(),
            {"name": "limited-adm", "admin": True, "prod": False, "code": False},
        )
        self.assertEqual(st, 200)
        limited = created["token"]

        # Cannot grant prod=True when actor lacks prod
        st, _, _ = self.req("POST", "/api/admin/tokens", limited, self.origin_headers(),
                            {"name": "esc-prod", "prod": True, "code": False})
        self.assertEqual(st, 403)

        # Cannot omit code (defaults to True) when actor lacks code
        st, _, _ = self.req("POST", "/api/admin/tokens", limited, self.origin_headers(),
                            {"name": "esc-default-code"})
        self.assertEqual(st, 403)

        # Explicit code=False, prod=False is allowed
        st, _, _ = self.req("POST", "/api/admin/tokens", limited, self.origin_headers(),
                            {"name": "sub-member", "prod": False, "code": False})
        self.assertEqual(st, 200)

        # Cannot self-escalate via PATCH
        _, _, listing = self.req("GET", "/api/admin/tokens", limited)
        by_name = {m["name"]: m["version"] for m in listing["items"]}
        st, _, _ = self.req("PATCH", "/api/admin/tokens/limited-adm", limited, self.origin_headers(),
                            {"prod": True, "version": by_name["limited-adm"]})
        self.assertEqual(st, 403)

        # Cannot rotate higher-privileged member holding prod/code
        st, _, _ = self.req("PATCH", "/api/admin/tokens/martin", limited, self.origin_headers(),
                            {"rotate": True, "version": by_name["martin"]})
        self.assertEqual(st, 403)

        audit = admin_audit.read_admin_audit(actor="limited-adm")["items"]
        self.assertTrue(any(r["action"] == "token.create" and r["ok"] is False for r in audit))
        self.assertTrue(any(r["action"] == "token.rotate" and r["ok"] is False for r in audit))

    def test_trusted_proxy_xff_right_to_left_invalid_xff_and_rate_limiter_cap(self):
        def fake_handler(headers, peer="127.0.0.1"):
            return SimpleNamespace(client_address=(peer, 12345), headers=headers)

        env = {"ELK_HTTP_TRUSTED_PROXIES": "127.0.0.1/32,172.16.0.0/12"}
        # Right-to-left skips trusted proxy 172.16.0.5, picks 198.51.100.7, ignores spoofed left 9.9.9.9
        ip = admin_auth.client_ip(
            fake_handler({"X-Forwarded-For": "9.9.9.9, 198.51.100.7, 172.16.0.5", "X-Real-IP": "1.2.3.4"}),
            environ=env,
        )
        self.assertEqual(ip, "198.51.100.7")

        # Non-empty but invalid XFF must fall back to peer and NOT fall through to X-Real-IP
        ip_bad = admin_auth.client_ip(
            fake_handler({"X-Forwarded-For": "not-an-ip, garbage", "X-Real-IP": "198.51.100.9"}),
            environ=env,
        )
        self.assertEqual(ip_bad, "127.0.0.1")

        # AuthRateLimiter respects max_entries and prunes expired bans/failures
        limiter = admin_auth.AuthRateLimiter(max_failures=2, window_sec=10, ban_sec=10, max_entries=5)
        for i in range(20):
            limiter.record_failure("10.0.0.%d" % i, now=100.0 + i * 0.01)
            limiter.record_failure("10.0.0.%d" % i, now=100.0 + i * 0.01)
        self.assertLessEqual(len(limiter._fails), 5)
        self.assertLessEqual(len(limiter._bans), 5)
        blocked, _ = limiter.check("10.0.0.19", now=105.0)
        self.assertTrue(blocked)
        blocked_after, _ = limiter.check("10.0.0.19", now=125.0)
        self.assertFalse(blocked_after)

    def test_duplicate_content_length_and_unauth_no_body_read_with_close(self):
        def raw_exchange(payload):
            with socket.create_connection(("127.0.0.1", self.port), timeout=2) as sock:
                sock.sendall(payload)
                sock.settimeout(2)
                chunks = []
                while True:
                    try:
                        chunk = sock.recv(4096)
                    except socket.timeout:
                        break
                    if not chunk:
                        break
                    chunks.append(chunk)
                    if b"\r\n\r\n" in b"".join(chunks):
                        break
                return b"".join(chunks).decode("utf-8", errors="replace")

        # 1) Conflicting duplicate Content-Length -> 400
        resp_dup = raw_exchange(
            b"POST /api/admin/tokens HTTP/1.1\r\n"
            b"Host: 127.0.0.1\r\n"
            b"Content-Length: 5\r\n"
            b"Content-Length: 10\r\n\r\n"
        )
        self.assertIn("400", resp_dup.splitlines()[0])

        # 2) Unauthenticated request claiming large Content-Length without sending body -> immediate 401 + Connection: close
        t0 = time.monotonic()
        resp_unauth = raw_exchange(
            b"POST /api/admin/tokens HTTP/1.1\r\n"
            b"Host: 127.0.0.1\r\n"
            b"Content-Length: 500000\r\n\r\n"
        )
        self.assertLess(time.monotonic() - t0, 1.5)
        self.assertIn("401", resp_unauth.splitlines()[0])
        self.assertIn("connection: close", resp_unauth.lower())

    def test_non_admin_403_write_rate_limit_and_audit_mode_0600(self):
        for _ in range(10):
            st, _, _ = self.req("POST", "/api/admin/doctor", self.user_token, self.origin_headers(), {})
            self.assertEqual(st, 403)
        before_count = len(admin_audit.read_admin_audit(actor="bob")["items"])
        self.assertEqual(before_count, 10)

        st, hdrs, _ = self.req("POST", "/api/admin/doctor", self.user_token, self.origin_headers(), {})
        self.assertEqual(st, 429)
        self.assertTrue(int(hdrs.get("Retry-After", "0")) >= 1)
        after_count = len(admin_audit.read_admin_audit(actor="bob")["items"])
        self.assertEqual(after_count, 10)

        if os.name != "nt":
            mode = os.stat(admin_audit.admin_audit_path()).st_mode & 0o777
            self.assertEqual(mode, 0o600)

    def test_huge_days_and_hours_do_not_overflow(self):
        for path in (
            "/api/admin/logs/audit?days=9999999999",
            "/api/admin/logs/calls?days=9999999999",
            "/api/admin/logs/calls?hours=9999999999",
            "/api/admin/logs/calls?until=0001-01-01T00:00:00&days=30",
        ):
            with self.subTest(path=path):
                st, _, data = self.req("GET", path, self.admin_token)
                self.assertEqual(st, 200, data)


class BackendCoreRegressionTests(unittest.TestCase):
    setUp = batch1.AdminBatch1Tests.setUp
    tearDown = batch1.AdminBatch1Tests.tearDown
    req = batch1.AdminBatch1Tests.req
    post = batch3.WorkbenchTests.post
    tool = batch3.WorkbenchTests.tool
    sample_repo = batch3.WorkbenchTests.sample_repo
    wait_job = batch3.WorkbenchTests.wait_job

    def test_prepare_respects_lease_without_touch_and_advances_with_refresh(self):
        c1 = self.sample_repo()
        _, t1 = self.post("code/prepare", {"env": "test", "repo": "orders", "index": False})
        r1 = self.wait_job(t1["id"])
        self.assertEqual(r1["status"], "success", r1)
        self.assertEqual(r1["result"]["commit"], c1)
        wt_name = r1["result"]["name"]

        # Place lease timestamp 60s in past (still inside 30-min lease)
        lease = self.cache / "lease" / (wt_name + ".stamp")
        before_mtime = time.time() - 60
        os.utime(lease, (before_mtime, before_mtime))
        recorded_mtime = lease.stat().st_mtime

        # Advance origin/beta to commit c2
        repo = self.cache.parent / "repos" / "orders"
        (repo / "sample" / "App.java").write_text("package sample;\nclass AppV2 {}\n")
        subprocess.check_call(
            ["git", "-C", str(repo), "-c", "user.name=Test", "-c", "user.email=test@example.invalid",
             "-c", "commit.gpgsign=false", "commit", "-qam", "v2"]
        )
        c2 = code.git(str(repo), "rev-parse", "HEAD").strip()
        code.git(str(repo), "update-ref", "refs/remotes/origin/beta", c2)

        # refresh=False fails because worktree is leased and MUST NOT refresh lease mtime
        _, t2 = self.post("code/prepare", {"env": "test", "repo": "orders", "index": False})
        r2 = self.wait_job(t2["id"])
        self.assertEqual(r2["status"], "failed", r2)
        self.assertAlmostEqual(lease.stat().st_mtime, recorded_mtime, places=2)

        # refresh=True advances to c2 and refreshes lease mtime
        _, t3 = self.post("code/prepare", {"env": "test", "repo": "orders", "index": False, "refresh": True})
        r3 = self.wait_job(t3["id"])
        self.assertEqual(r3["status"], "success", r3)
        self.assertEqual(r3["result"]["commit"], c2)
        self.assertGreater(lease.stat().st_mtime, recorded_mtime + 10)

    def test_index_runner_timeout_kills_process_and_observe_timeout(self):
        wt = self.cache / "worktrees" / "timeout-wt"
        wt.mkdir(parents=True)
        run_id = "a" * 32
        metadata = runner.run_path(str(self.cache), run_id, ".json")
        state = {
            "cache": str(self.cache),
            "worktree": str(wt),
            "name": "timeout-wt",
            "commit": "0123456789abcdef",
            "run_id": run_id,
            "status": "starting",
            "pid": None,
            "deadline": time.time() + 60,
            "timeout": 1,
        }
        runner.write_json(metadata, state)
        runner.write_json(code._index_file({"cache": str(self.cache)}, "timeout-wt"), state)

        t0 = time.monotonic()
        runner.run(metadata, [sys.executable, "-c", "import time; time.sleep(30)"])
        self.assertLess(time.monotonic() - t0, 5.0)
        final_meta = runner.read_json(metadata)
        final_cur = runner.read_json(code._index_file({"cache": str(self.cache)}, "timeout-wt"))
        self.assertEqual(final_meta["status"], "failed")
        self.assertEqual(final_cur["status"], "failed")

        # observe() exits with RuntimeError once observation budget is exceeded
        runner.write_json(metadata, dict(state, status="running", pid=os.getpid()))
        ticks = iter([0.0, 200.0])
        with patch.object(admin_code_jobs.runner, "index_timeout", return_value=1), \
             patch.object(admin_code_jobs.time, "monotonic", side_effect=lambda: next(ticks)), \
             patch.object(code, "index_job_active", return_value=True):
            with self.assertRaises(RuntimeError) as ctx:
                admin_code_jobs.observe(dict(state))
        self.assertIn("超时", str(ctx.exception))

    def test_corrupt_index_json_is_fail_closed(self):
        self.sample_repo()
        _, prep = self.post("code/prepare", {"env": "test", "repo": "orders", "index": False})
        res = self.wait_job(prep["id"])
        wt_name = res["result"]["name"]
        wt = self.cache / "worktrees" / wt_name
        lease = self.cache / "lease" / (wt_name + ".stamp")
        if lease.exists():
            lease.unlink()
        os.utime(wt, (1, 1))
        os.utime(wt / ".git", (1, 1))

        idx_file = self.cache / "index" / (wt_name + ".json")
        idx_file.parent.mkdir(parents=True, exist_ok=True)
        idx_file.write_text("{truncated-json", encoding="utf-8")

        cfg = code.load_code_config()
        self.assertTrue(code.worktree_protected(cfg, wt_name))
        self.assertEqual(code.index_state(cfg, str(wt), wt_name)["state"], "unknown")

        st, preview = self.post("storage/gc", {"dry_run": True})
        self.assertEqual(st, 200)
        self.assertNotIn(wt_name, [i["name"] for i in preview["items"]])

        version = admin_storage.directory_version(os.lstat(wt))
        st, _, _ = self.req(
            "DELETE", "/api/admin/storage/worktree", self.admin_token,
            {"Origin": "http://127.0.0.1:%d" % self.port}, {"name": wt_name, "version": version},
        )
        self.assertEqual(st, 409)
        self.assertTrue(wt.exists())

        st, task = self.post("storage/index", {"name": wt_name, "version": version})
        self.assertEqual(st, 202)
        done = self.wait_job(task["id"])
        self.assertEqual(done["status"], "failed")

    def test_corrupt_checkpoint_and_git_error_do_not_block_task_db_init(self):
        dbpath = str(self.cache / "admin-tasks.db")
        with admin_tasks.database(dbpath) as db:
            db.execute(
                "INSERT INTO tasks VALUES ('ok-1','doctor','{}','martin',?,'success','{}',NULL,NULL,NULL)",
                (time.time(),),
            )
            db.execute(
                "INSERT INTO tasks VALUES ('bad-cp','index','{}','martin',?,'running',NULL,NULL,NULL,'{bad-json')",
                (time.time(),),
            )
            cloning_cp = json.dumps({"stage": "cloning", "local": str(self.cache / "fake-repo"), "repo": "fake"})
            (self.cache / "fake-repo" / ".git").mkdir(parents=True)
            db.execute(
                "INSERT INTO tasks VALUES ('bad-git','clone',?,'martin',?,'running',NULL,NULL,NULL,?)",
                (json.dumps({"git_url": "https://git.test/g/fake.git"}), time.time(), cloning_cp),
            )
        admin_tasks._initialized.discard(dbpath)
        with patch.object(code, "git", side_effect=core.ElkError("git hung")):
            listing = admin_tasks.lookup()
        by_id = {r["id"]: r for r in listing["items"]}
        self.assertEqual(by_id["ok-1"]["status"], "success")
        self.assertEqual(by_id["bad-cp"]["status"], "failed")
        self.assertEqual(by_id["bad-git"]["status"], "failed")
        self.assertIn(dbpath, admin_tasks._initialized)

    def test_maintenance_permissions_disabled_tools_and_remove_worktree_timeout_and_dirty_gate(self):
        # 1) code=False admin cannot call /repos/sync
        _, created = self.post("tokens", {"name": "no-code-adm", "admin": True, "code": False, "prod": False})
        no_code = created["token"]
        self.assertEqual(self.post("repos/sync", {}, token=no_code)[0], 403)

        # 2) DISABLED tools enforced on /repos/sync and /doctor
        with patch.object(http, "DISABLED", {"code_repos", "elk_doctor"}):
            self.assertEqual(self.post("repos/sync", {})[0], 403)
            self.assertEqual(self.post("doctor", {})[0], 403)

        # 3) Real git worktree dirty gate + TimeoutExpired in gitnexus remove does not 500
        self.sample_repo()
        _, prep = self.post("code/prepare", {"env": "test", "repo": "orders", "index": False})
        wt_name = self.wait_job(prep["id"])["result"]["name"]
        wt = self.cache / "worktrees" / wt_name
        lease = self.cache / "lease" / (wt_name + ".stamp")
        if lease.exists():
            lease.unlink()

        # Make worktree dirty -> 409
        app_java = wt / "sample" / "App.java"
        orig_text = app_java.read_text(encoding="utf-8")
        app_java.write_text(orig_text + "// dirty\n", encoding="utf-8")
        version = admin_storage.directory_version(os.lstat(wt))
        st, _, _ = self.req(
            "DELETE", "/api/admin/storage/worktree", self.admin_token,
            {"Origin": "http://127.0.0.1:%d" % self.port}, {"name": wt_name, "version": version},
        )
        self.assertEqual(st, 409)
        self.assertTrue(wt.exists())

        # Clean worktree + simulate .gitnexus present & gitnexus remove timing out -> still 200 and deleted
        app_java.write_text(orig_text, encoding="utf-8")
        (wt / ".gitnexus").mkdir(exist_ok=True)
        version = admin_storage.directory_version(os.lstat(wt))
        real_run = subprocess.run

        def timeout_gitnexus(cmd, *args, **kwargs):
            if any("remove" == str(c) for c in cmd) and any("gitnexus" in str(c) for c in cmd):
                raise subprocess.TimeoutExpired(cmd=cmd, timeout=120)
            return real_run(cmd, *args, **kwargs)

        with patch.object(code, "gitnexus", return_value={"argv": ["gitnexus"], "error": None}), \
             patch.object(code, "_gitnexus_env", return_value=dict(os.environ)), \
             patch.object(code.subprocess, "run", side_effect=timeout_gitnexus):
            st, _, payload = self.req(
                "DELETE", "/api/admin/storage/worktree", self.admin_token,
                {"Origin": "http://127.0.0.1:%d" % self.port}, {"name": wt_name, "version": version},
            )
        self.assertEqual(st, 200, payload)
        self.assertFalse(wt.exists())

    def test_large_log_cr_progress_and_overlong_lines_bounded(self):
        log_path = self.cache / "gc.log"
        long_line = "MATCH-" + ("A" * 20000)
        with log_path.open("wb") as f:
            # > 2MB of carriage-return progress without newlines
            f.write(b"progress 10%\r" * 200000)
            f.write(b"\n" + long_line.encode("utf-8") + b"\n")

        tail_res = admin_logs.read_op_log("gc.log", lines=5)
        self.assertTrue(tail_res["truncated"])
        self.assertTrue(tail_res["lines"])
        self.assertLessEqual(len(tail_res["lines"][-1]), admin_logs.MAX_LINE_CHARS + 16)
        self.assertTrue(tail_res["lines"][-1].endswith("…(已截断)"))

        grep_res = admin_logs.read_op_log("gc.log", lines=5, grep="MATCH-")
        self.assertEqual(len(grep_res["lines"]), 1)
        self.assertLessEqual(len(grep_res["lines"][0]), admin_logs.MAX_LINE_CHARS + 16)
        self.assertTrue(grep_res["lines"][0].endswith("…(已截断)"))

    def test_workbench_cat_preservation_code_services_env_none_agg_tz_and_force_conflict(self):
        # 1) ElkError retains classified cat in mcp.log (not degraded to "other")
        err_401 = core.ElkError("HTTP 401 Unauthorized")
        err_401.status = 401
        with patch.object(core, "search_result", side_effect=err_401):
            st, _ = self.tool("elk_search", {"env": "test", "query": "err"})
        self.assertEqual(st, 502)
        last = json.loads(pathlib.Path(diag.log_path()).read_text(encoding="utf-8").splitlines()[-1])
        self.assertEqual(last["cat"], "auth_401")

        # 2) code_services without env passes env=None (works even without default ELK env)
        captured_env = []
        with patch.dict(os.environ, {"ELK_ENVS": "", "ELK_DEFAULT_ENV": ""}), \
             patch.object(code, "op_services", side_effect=lambda ccfg, a, env: (captured_env.append(env), "ok")[1]):
            st, res = self.tool("code_services", {})
        self.assertEqual(st, 200, res)
        self.assertEqual(captured_env, [None])

        # 3) elk_agg with empty tz="" normalizes to "+08:00"
        seen_tz = []
        with patch.object(core, "op_agg", side_effect=lambda env, p, tz, **kw: (seen_tz.append(p.get("tz")), {"trend": False, "notes": [], "buckets": []})[1]):
            st, _ = self.tool("elk_agg", {"env": "test", "field": "level", "tz": ""})
        self.assertEqual(st, 200)
        self.assertEqual(seen_tz, ["+08:00"])

        # 4) DELETE /storage/worktree 400 validation writes failure audit
        st, _, _ = self.req(
            "DELETE", "/api/admin/storage/worktree", self.admin_token,
            {"Origin": "http://127.0.0.1:%d" % self.port}, {"name": "../evil", "version": "1"},
        )
        self.assertEqual(st, 400)
        del_audits = admin_audit.read_admin_audit(action="storage.delete")["items"]
        self.assertTrue(any(r["ok"] is False for r in del_audits))

        # 5) force=True index request when non-force build is active returns conflict (failed task)
        sha = self.sample_repo()
        _, prep = self.post("code/prepare", {"env": "test", "repo": "orders", "index": False})
        wt_name = self.wait_job(prep["id"])["result"]["name"]
        cfg = code.load_code_config()
        runner.write_json(code._index_file(cfg, wt_name), {
            "run_id": "b" * 32, "commit": sha, "status": "running", "pid": os.getpid(), "force": False,
        })
        with patch.object(code, "_alive", return_value=True):
            st, task = self.post("storage/index", {"name": wt_name, "commit": sha})
            self.assertEqual(st, 202)
            done = self.wait_job(task["id"])
        self.assertEqual(done["status"], "failed")
        self.assertIn("强制重建", done["error"])

    def test_mask_text_secrets_and_overview_storage_edge_cases(self):
        sample = (
            "tool=elk_doctor elk_fields elk_search "
            "tok=elk_abcdefghijklmnopqrstuvwxyz123456 "
            "gl=glpat-secretToken12345 "
            "hdr=Bearer my-super-secret-jwt-token "
            "url=https://alice:s3cr3tPass@gitlab.example.com/team/repo.git"
        )
        masked = diag._mask_text(sample)
        self.assertIn("elk_doctor", masked)
        self.assertIn("elk_fields", masked)
        self.assertIn("elk_search", masked)
        self.assertNotIn("elk_abcdefghijklmnopqrstuvwxyz123456", masked)
        self.assertNotIn("glpat-secretToken12345", masked)
        self.assertNotIn("my-super-secret-jwt-token", masked)
        self.assertNotIn("s3cr3tPass", masked)

        # Empty exception message in overview connectivity snapshot does not raise IndexError
        with patch.object(admin_overview.core, "op_ping", side_effect=RuntimeError("")):
            snap = admin_overview._collect_elk_connectivity_snapshot()
        test_item = [x for x in snap["items"] if x["env"] == "test"][0]
        self.assertEqual(test_item["status"], "error")
        self.assertEqual(test_item["detail"], "RuntimeError")

        # GITNEXUS_REGISTRY containing JSON null does not raise TypeError in runtime_inventory
        reg = self.cache / "registry.json"
        reg.write_text("null", encoding="utf-8")
        wt_dir = self.cache / "worktrees"
        wt_dir.mkdir(exist_ok=True)
        with patch.object(diag, "GITNEXUS_REGISTRY", str(reg)):
            inv = admin_storage.runtime_inventory(str(self.cache), str(wt_dir), [])
        self.assertEqual(inv["失效索引登记"], [])


if __name__ == "__main__":
    unittest.main()
