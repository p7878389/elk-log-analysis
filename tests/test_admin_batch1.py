"""Batch 1 (查看故障) tests: strict admin auth, origin & rate limit, call audit, op logs, overview singleflight, static UI."""
from http.client import HTTPConnection
import tracemalloc
from http.server import BaseHTTPRequestHandler, HTTPServer
import json
import os
import pathlib
import sys
import tempfile
import threading
import time
import unittest
from datetime import datetime, timedelta
from unittest.mock import patch

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1] / "scripts"))
import admin_api
import admin_audit
import admin_auth
import admin_gc
import admin_logs
import admin_overview
import admin_tasks
import diag
import mcp_http as http


class AdminImportCompatibilityTests(unittest.TestCase):
    def test_old_constant_imports(self):
        from admin_api import AUDIT_LOG_BACKUPS, AUDIT_LOG_MAX, LOOPBACK_HOSTS, SAFE_INDEX_LOG

        self.assertIs(AUDIT_LOG_BACKUPS, admin_audit.AUDIT_LOG_BACKUPS)
        self.assertIs(AUDIT_LOG_MAX, admin_audit.AUDIT_LOG_MAX)
        self.assertIs(LOOPBACK_HOSTS, admin_auth.LOOPBACK_HOSTS)
        self.assertIs(SAFE_INDEX_LOG, admin_logs.SAFE_INDEX_LOG)


class AdminBatch1Tests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.cache = pathlib.Path(self.tmp.name) / "cache"
        self.cache.mkdir()
        self.tokens_path = pathlib.Path(self.tmp.name) / "tokens.json"
        self.admin_token = "elk_admin_secret_123"
        self.user_token = "elk_user_secret_456"
        self.disabled_token = "elk_disabled_secret_789"
        self.tokens_path.write_text(json.dumps({"tokens": [
            {"name": "martin", "sha256": http.sha256(self.admin_token), "prod": True, "admin": True, "code": True},
            {"name": "bob", "sha256": http.sha256(self.user_token), "prod": False, "admin": False, "code": True},
            {"name": "off", "sha256": http.sha256(self.disabled_token), "prod": True, "admin": True, "disabled": True},
        ]}), encoding="utf-8")

        self.env_patch = patch.dict(os.environ, {
            "ELK_CODE_CACHE": str(self.cache),
            "ELK_CODE_ROOT": "",
            "ELK_ENVS": "test,prod",
            "ELK_DEFAULT_ENV": "test",
            "ELK_TEST_URL": "http://127.0.0.1:19200",
            "ELK_PROD_URL": "http://127.0.0.1:19201",
            "ELK_PROD_PRODUCTION": "true",
        }, clear=False)
        self.env_patch.start()
        for k in ("ELK_HTTP_ADMIN_ORIGIN", "ELK_DOMAIN", "ELK_HTTP_TRUSTED_PROXIES", "ELK_HTTP_CERT"):
            os.environ.pop(k, None)

        self.tokens_obj = http.Tokens(str(self.tokens_path))
        self.tokens_patch = patch.object(http, "TOKENS", self.tokens_obj)
        self.tokens_file_patch = patch.object(http, "TOKENS_FILE", str(self.tokens_path))
        self.no_auth_patch = patch.object(http, "NO_AUTH", False)
        self.admin_ui_patch = patch.object(http, "ADMIN_UI", True)
        self.host_patch = patch.object(http, "HOST", "127.0.0.1")
        for p in (self.tokens_patch, self.tokens_file_patch, self.no_auth_patch, self.admin_ui_patch, self.host_patch):
            p.start()

        admin_auth.RATE_LIMITER.reset()
        admin_auth.FORBIDDEN_WRITE_LIMITER.reset()
        admin_api.SNAPSHOTS.reset()
        with admin_gc._lock:
            admin_gc._previews.clear()

        self.server = http.HTTPServer(("127.0.0.1", 0), http.Handler)
        self.port = self.server.server_address[1]
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(timeout=3)
        for pool in list(admin_tasks._workers.values()):
            try:
                pool.submit(lambda: None).result(timeout=3)
            except Exception:
                pass
        with admin_tasks._lock:
            admin_tasks._initialized.clear()
            admin_tasks._pending_finishes.clear()
            admin_tasks._last_prune.clear()
        with admin_gc._lock:
            admin_gc._previews.clear()
        for p in (self.host_patch, self.admin_ui_patch, self.no_auth_patch, self.tokens_file_patch, self.tokens_patch, self.env_patch):
            p.stop()
        admin_auth.RATE_LIMITER.reset()
        admin_auth.FORBIDDEN_WRITE_LIMITER.reset()
        admin_api.SNAPSHOTS.reset()
        self.tmp.cleanup()

    def req(self, method, path, token=None, headers=None, body=None):
        conn = HTTPConnection("127.0.0.1", self.port, timeout=5)
        try:
            hdrs = {}
            if token:
                hdrs["Authorization"] = "Bearer " + token
            if body is not None:
                if not isinstance(body, (bytes, bytearray)):
                    body = json.dumps(body).encode("utf-8")
                hdrs["Content-Type"] = "application/json"
            hdrs.update(headers or {})
            conn.request(method, path, body=body, headers=hdrs)
            resp = conn.getresponse()
            raw = resp.read()
            ctype = resp.getheader("Content-Type") or ""
            parsed = json.loads(raw.decode("utf-8")) if ("application/json" in ctype and raw) else raw
            return resp.status, dict(resp.getheaders()), parsed
        finally:
            conn.close()

    def test_proxy_terminal_results(self):
        cases = [
            ("application/json", b'{"jsonrpc":"2.0","id":7,"result":{"isError":true}}', False),
            ("text/event-stream", b'data: {"id":7,"error":{"code":-1}}\r\n\r\n', False),
            ("text/event-stream", b'data: {"id":8,"result":{}}\n\n', False),
            ("text/event-stream", b': ping\n\ndata: {"id":7,\ndata: "result":{}}\n\n', True),
        ]
        class Peer(BaseHTTPRequestHandler):
            def do_POST(peer):
                peer.rfile.read(int(peer.headers["Content-Length"]))
                peer.send_response(200)
                peer.send_header("Content-Type", content_type)
                if content_type == "application/json":
                    peer.send_header("Content-Length", str(len(payload)))
                peer.end_headers()
                peer.wfile.write(payload)

        with HTTPServer(("127.0.0.1", 0), Peer) as upstream:
            worker = threading.Thread(target=upstream.serve_forever, daemon=True)
            worker.start()
            try:
                with patch.object(http, "GITNEXUS", True), patch.object(http, "GN_PORT", upstream.server_port):
                    for n, (content_type, payload, expected) in enumerate(cases, 1):
                        with self.subTest(n=n):
                            status, _, result = self.req("POST", http.GN_PREFIX + "/mcp", self.admin_token,
                                body={"jsonrpc":"2.0","id":7,"method":"tools/call","params":{"name":"query"}})
                            self.assertEqual(status, 200)
                            self.assertEqual(result, json.loads(payload) if content_type == "application/json" else payload)
                            for _ in range(50):
                                path = pathlib.Path(diag.log_path())
                                records = path.read_text().splitlines() if path.exists() else []
                                if len(records) >= n:
                                    break
                                time.sleep(.01)
                            self.assertEqual(len(records), n)
                            record = json.loads(records[-1])
                            self.assertEqual(record["ok"], expected)
                            if n == 3:
                                self.assertIn("未知", record["err"])
            finally:
                upstream.shutdown()
                worker.join()

    def test_large_log_tail_memory(self):
        path = self.cache / "gc.log"
        with path.open("wb") as out:
            for _ in range(160):
                out.write((b"x" * 99 + b"\n") * 1024)
            out.write("目标 first\r\n目标 last".encode())
        for keyword in (None, "目标"):
            with self.subTest(keyword=keyword):
                tracemalloc.start()
                try:
                    result = admin_api.read_op_log("gc.log", 2, keyword)
                    peak = tracemalloc.get_traced_memory()[1]
                finally:
                    tracemalloc.stop()
                self.assertEqual(result["lines"], ["目标 first", "目标 last"])
                self.assertEqual(result["truncated"], keyword is None)
                self.assertLess(peak, 2 * 1024 * 1024)
                if keyword:
                    self.assertEqual(result["total_matched"], 2)

    def test_strict_admin_auth_with_and_without_no_auth(self):
        for no_auth in (False, True):
            with self.subTest(no_auth=no_auth), patch.object(http, "NO_AUTH", no_auth):
                admin_auth.RATE_LIMITER.reset()
                # 缺失、无效、停用均返回 401（NO_AUTH=True 也不允许匿名）
                self.assertEqual(self.req("GET", "/api/admin/me")[0], 401)
                self.assertEqual(self.req("GET", "/api/admin/me", token="wrong")[0], 401)
                self.assertEqual(self.req("GET", "/api/admin/me", token=self.disabled_token)[0], 401)
                # 普通成员返回 403
                self.assertEqual(self.req("GET", "/api/admin/me", token=self.user_token)[0], 403)
                # 具名管理员返回 200 且带 no-store
                status, hdrs, data = self.req("GET", "/api/admin/me", token=self.admin_token)
                self.assertEqual(status, 200)
                self.assertEqual(hdrs.get("Cache-Control"), "no-store")
                self.assertEqual(data["user"]["name"], "martin")
                self.assertTrue(data["user"]["admin"])

    def test_origin_policy_non_loopback_and_elk_domain(self):
        # 非回环且未配置 Origin / Domain → GET 可读，写接口 403
        with patch.object(http, "HOST", "0.0.0.0"):
            st, _, me = self.req("GET", "/api/admin/me", token=self.admin_token)
            self.assertEqual(st, 200)
            self.assertFalse(me["write_enabled"])
            self.assertIn("ELK_HTTP_ADMIN_ORIGIN", me["write_hint"])
            # 写接口无论带不带 Origin、带伪造 Host 都 403
            self.assertEqual(self.req("POST", "/api/admin/unknown", token=self.admin_token,
                                      headers={"Origin": "http://127.0.0.1:%d" % self.port, "Host": "evil.test"}, body={})[0], 403)
            self.assertEqual(self.req("POST", "/api/admin/unknown", token=self.admin_token, body={})[0], 403)

            # 配置 ELK_DOMAIN 后自动推导 https://<ELK_DOMAIN>
            with patch.dict(os.environ, {"ELK_DOMAIN": "elk-mcp.example.com"}):
                st, _, me2 = self.req("GET", "/api/admin/me", token=self.admin_token)
                self.assertTrue(me2["write_enabled"])
                self.assertEqual(me2["write_origins"], ["https://elk-mcp.example.com"])
                # 不同协议/端口/缺失/null 均 403
                for bad_origin in (None, "null", "http://elk-mcp.example.com", "https://elk-mcp.example.com:8443", "https://evil.example.com"):
                    hdr = {"Origin": bad_origin} if bad_origin is not None else {}
                    self.assertEqual(self.req("POST", "/api/admin/unknown", token=self.admin_token, headers=hdr, body={})[0], 403)
                # 精确匹配公开 Origin 通过同源检查（落到 404 未知路径而非 403）
                self.assertEqual(self.req("POST", "/api/admin/unknown", token=self.admin_token,
                                          headers={"Origin": "https://elk-mcp.example.com"}, body={})[0], 404)

    def test_rate_limit_direct_vs_trusted_proxy(self):
        # 直连：伪造 X-Forwarded-For 不改变限流键，连续 10 次 401 后触发 429
        for i in range(10):
            st, _, _ = self.req("GET", "/api/admin/me", token="bad", headers={"X-Forwarded-For": "10.0.0.%d" % (i + 1)})
            self.assertEqual(st, 401)
        st, hdrs, _ = self.req("GET", "/api/admin/me", token=self.admin_token, headers={"X-Forwarded-For": "10.0.0.99"})
        self.assertEqual(st, 429)
        self.assertTrue(int(hdrs.get("Retry-After", "0")) >= 1)

        # 可信代理：按真实客户端 IP 分别限流
        admin_auth.RATE_LIMITER.reset()
        with patch.dict(os.environ, {"ELK_HTTP_TRUSTED_PROXIES": "127.0.0.1/32"}):
            for _ in range(10):
                self.assertEqual(self.req("GET", "/api/admin/me", token="bad", headers={"X-Real-IP": "198.51.100.10"})[0], 401)
            # 该客户端被封 429
            self.assertEqual(self.req("GET", "/api/admin/me", token=self.admin_token, headers={"X-Real-IP": "198.51.100.10"})[0], 429)
            # 另一客户端不受影响
            self.assertEqual(self.req("GET", "/api/admin/me", token=self.admin_token, headers={"X-Real-IP": "198.51.100.20"})[0], 200)

    def test_denied_prod_call_logged_once_without_refs_and_shared_with_audit(self):
        # bob 无 prod 权限，尝试查询生产日志（带 trace 参数）
        rpc = {"jsonrpc": "2.0", "id": 1, "method": "tools/call",
               "params": {"name": "elk_search", "arguments": {"env": "prod", "confirm_production": True, "trace": "tr-secret-999"}}}
        st, _, res = self.req("POST", "/mcp", token=self.user_token, body=rpc)
        self.assertEqual(st, 200)
        self.assertTrue(res["result"]["isError"])

        # 审计日志仅新增一条，带 user=bob、ok=False、cat=prod_guard，且无 ref_trace_id
        st, _, calls = self.req("GET", "/api/admin/logs/calls?hours=24", token=self.admin_token)
        self.assertEqual(st, 200)
        self.assertEqual(calls["summary"]["total"], 1)
        self.assertEqual(calls["summary"]["fail"], 1)
        item = calls["items"][0]
        self.assertEqual(item["user"], "bob")
        self.assertEqual(item["tool"], "elk_search")
        self.assertEqual(item["env"], "prod")
        self.assertEqual(item["cat"], "prod_guard")
        self.assertNotIn("ref_trace_id", item)

        # 按 event_id 可精准回查同一条记录
        st, _, by_id = self.req("GET", "/api/admin/logs/calls?event_id=" + item["id"], token=self.admin_token)
        self.assertEqual(st, 200)
        self.assertEqual(len(by_id["items"]), 1)
        self.assertEqual(by_id["items"][0]["id"], item["id"])

    def test_allowed_call_records_safe_refs_without_raw_query_or_stack(self):
        rec1 = diag.log_call("elk_trace", {"env": "test", "trace_id": "tr-abc123456", "query": "password=123"},
                             False, 120, err="超时", user="martin", include_refs=True)
        rec2 = diag.log_call("code_locate", {"env": "test", "host": "order-gw-6f8b9c7-x9k2p", "repo": "order-platform",
                                             "stack": "at com.foo.Bar.baz(Bar.java:10) phone=13812345678"},
                             False, 80, err="定位超时", user="martin", include_refs=True)
        self.assertEqual(rec1.get("ref_trace_id"), "tr-abc123456")
        self.assertNotIn("password=123", json.dumps(rec1))
        self.assertEqual(rec2.get("ref_host"), "order-gw-6f8b9c7-x9k2p")
        self.assertEqual(rec2.get("ref_repo"), "order-platform")
        self.assertNotIn("13812345678", json.dumps(rec2))
        self.assertNotIn("Bar.java", json.dumps(rec2))

    def test_rotation_coverage_honesty_and_empty_state(self):
        # 1) 空文件 → 暂无可用记录
        st, _, empty = self.req("GET", "/api/admin/logs/calls?days=30", token=self.admin_token)
        self.assertEqual(st, 200)
        self.assertEqual(empty["coverage"]["status"], "empty")
        self.assertEqual(empty["coverage"]["label"], "暂无可用记录")

        # 2) 存在轮转文件 mcp.log.1 且仅覆盖最近 2 天，请求 30 天 → partial + 仅统计现存日志
        now = datetime.now()
        d1 = (now - timedelta(days=1)).strftime("%Y-%m-%dT10:00:00")
        d0 = now.strftime("%Y-%m-%dT10:00:00")
        (self.cache / "mcp.log.1").write_text(json.dumps({"id": "e1", "ts": d1, "tool": "elk_search", "ok": True, "ms": 50, "user": "martin"}) + "\n", encoding="utf-8")
        (self.cache / "mcp.log").write_text(json.dumps({"id": "e2", "ts": d0, "tool": "elk_search", "ok": False, "ms": 90, "user": "bob", "cat": "timeout"}) + "\n", encoding="utf-8")
        st, _, partial = self.req("GET", "/api/admin/logs/calls?days=30", token=self.admin_token)
        self.assertEqual(st, 200)
        self.assertEqual(partial["coverage"]["status"], "partial")
        self.assertTrue(partial["coverage"]["rotated_truncated"])
        self.assertIn("仅统计现存日志", partial["coverage"]["label"])
        # 趋势桶不应伪造缺失的 28 天为 0
        self.assertLessEqual(len(partial["trend"]), 2)

    def test_op_log_whitelist_and_traversal_blocked(self):
        (self.cache / "repo-sync").mkdir(parents=True, exist_ok=True)
        (self.cache / "repo-sync" / "sync.log").write_text("line1 phone 13812345678\nline2 ok\n", encoding="utf-8")
        (self.cache / "index").mkdir(parents=True, exist_ok=True)
        (self.cache / "index" / "demo@beta.log").write_text("indexed successfully\n", encoding="utf-8")

        st, _, files = self.req("GET", "/api/admin/logs/files", token=self.admin_token)
        self.assertEqual(st, 200)
        names = [f["name"] for f in files["files"]]
        self.assertIn("sync.log", names)
        self.assertIn("index/demo@beta.log", names)

        st, _, log_res = self.req("GET", "/api/admin/logs/file?name=sync.log&grep=phone", token=self.admin_token)
        self.assertEqual(st, 200)
        self.assertEqual(len(log_res["lines"]), 1)
        self.assertIn("138****5678", log_res["lines"][0])
        self.assertNotIn("13812345678", log_res["lines"][0])

        # 路径穿越与非白名单一律 403
        for bad in ("mcp.log", "../tokens.json", "index/../../etc/passwd", "/etc/passwd", "index/a/b.log"):
            self.assertEqual(self.req("GET", "/api/admin/logs/file?name=" + bad, token=self.admin_token)[0], 403)

    def test_overview_non_blocking_and_singleflight(self):
        started = threading.Event()
        release = threading.Event()
        calls = {"storage": 0, "elk": 0}

        def slow_storage():
            calls["storage"] += 1
            started.set()
            release.wait(timeout=3)
            return {"worktrees_bytes": 1024, "repos_bytes": 2048, "repo_count": 1,
                    "disk_used_pct": 10.0, "worktree_counts": {"fresh": 1}}

        def fake_elk():
            calls["elk"] += 1
            return {"default_env": "test", "total": 2, "non_prod_total": 1, "non_prod_ok": 1, "prod_count": 1, "items": []}

        with patch.dict(admin_api.SNAPSHOTS._slots["storage"], {"fn": slow_storage}), \
             patch.dict(admin_api.SNAPSHOTS._slots["elk_connectivity"], {"fn": fake_elk}):
            t0 = time.monotonic()
            # 并发 10 个首屏请求，必须立即返回且只触发 1 次扫描
            results = []
            threads = []
            def worker():
                results.append(self.req("GET", "/api/admin/overview", token=self.admin_token))
            for _ in range(10):
                th = threading.Thread(target=worker)
                th.start()
                threads.append(th)
            for th in threads:
                th.join(timeout=3)
            elapsed = time.monotonic() - t0
            self.assertLess(elapsed, 1.5)
            self.assertEqual(len(results), 10)
            self.assertTrue(all(r[0] == 200 for r in results))
            self.assertTrue(started.wait(timeout=1))
            self.assertEqual(calls["storage"], 1)
            release.set()
            for _ in range(100):
                if not admin_api.SNAPSHOTS._slots["storage"]["refreshing"]:
                    break
                time.sleep(0.01)
            self.assertFalse(admin_api.SNAPSHOTS._slots["storage"]["refreshing"])

    def test_elk_connectivity_never_probes_production(self):
        probed = []
        def fake_ping(env, interactive=False):
            probed.append(env["_name"])
            return "ok"
        with patch.object(admin_overview.core, "op_ping", side_effect=fake_ping):
            res = admin_overview._collect_elk_connectivity_snapshot()
        self.assertEqual(probed, ["test"])
        self.assertEqual(res["prod_count"], 1)
        prod_item = [x for x in res["items"] if x["env"] == "prod"][0]
        self.assertEqual(prod_item["status"], "protected_unprobed")

    def test_admin_audit_fail_closed_vs_fail_open(self):
        with patch("builtins.open", side_effect=OSError("No space left on device")):
            with self.assertRaises(admin_api.AuditWriteError):
                admin_api.write_admin_audit("martin", "token.create", "alice", True, fail_closed=True)
            warn = admin_api.write_admin_audit("martin", "storage.gc", "worktrees", True, fail_closed=False)
            self.assertIsNotNone(warn)
            self.assertIn("写入失败", warn)

    def test_static_ui_csp_and_no_inline_or_innerhtml(self):
        st, hdrs, html = self.req("GET", "/admin")
        self.assertEqual(st, 200)
        self.assertIn("script-src 'self'", hdrs.get("Content-Security-Policy", ""))
        html_text = html.decode("utf-8")
        self.assertNotIn("onclick=", html_text)
        self.assertNotIn("<script>", html_text)

        self.assertIn('<script type="module" src="/admin/app.js">', html_text)
        for module in pathlib.Path(admin_api.UI_DIR).glob("*.js"):
            with self.subTest(module=module.name):
                st, headers, js = self.req("GET", "/admin/" + module.name)
                self.assertEqual(st, 200)
                self.assertIn("javascript", headers["Content-Type"])
                js_text = js.decode("utf-8")
                for forbidden in ("innerHTML", "outerHTML", "insertAdjacentHTML", "document.write", "eval(", "new Function"):
                    self.assertNotIn(forbidden, js_text)

        self.assertEqual(self.req("GET", "/admin/../mcp_http.py")[0], 404)
        self.assertEqual(self.req("GET", "/admin/%2e%2e/mcp_http.py")[0], 404)


if __name__ == "__main__":
    unittest.main()
