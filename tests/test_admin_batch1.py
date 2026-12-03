"""Batch 1 (查看故障) tests: strict admin auth, origin & rate limit, call audit, op logs, overview singleflight, static UI."""
from http.client import HTTPConnection
import tracemalloc
from http.server import BaseHTTPRequestHandler, HTTPServer
import json
import os
import pathlib
import re
import sqlite3
import sys
import tempfile
import threading
import time
import unittest
from datetime import datetime, timedelta
from types import SimpleNamespace
from unittest.mock import patch

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1] / "scripts"))
import admin_api
import admin_audit
import admin_auth
import admin_gc
import admin_logs
import admin_overview
import admin_storage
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
        self.assertEqual(hdrs.get("Content-Security-Policy"), admin_api.CSP_HEADER)
        self.assertIn("script-src 'self'", hdrs.get("Content-Security-Policy", ""))
        self.assertEqual(hdrs.get("X-Content-Type-Options"), "nosniff")
        self.assertEqual(hdrs.get("Referrer-Policy"), "no-referrer")
        self.assertEqual(hdrs.get("X-Frame-Options"), "DENY")
        self.assertEqual(hdrs.get("Cache-Control"), "no-cache")

        html_text = html.decode("utf-8")
        html_lower = html_text.lower()
        self.assertNotIn("onclick=", html_lower)
        self.assertNotIn("<script>", html_lower)
        self.assertNotIn("javascript:", html_lower)

        script_tags = re.findall(r"<script\b[^>]*>", html_text, flags=re.IGNORECASE)
        self.assertTrue(script_tags, "/admin HTML 应包含外部 module script 标签")
        for tag in script_tags:
            self.assertRegex(tag, r'\bsrc=["\']/admin/[^"\']+\.js["\']')
        self.assertTrue(
            any(
                re.search(r'\btype=["\']module["\']', tag, flags=re.IGNORECASE)
                and re.search(r'\bsrc=["\']/admin/[^"\']+\.js["\']', tag, flags=re.IGNORECASE)
                for tag in script_tags
            ),
            "/admin HTML 应通过 <script type=\"module\" ... src=\"/admin/...\"> 加载脚本",
        )

        link_tags = re.findall(r"<link\b[^>]*>", html_text, flags=re.IGNORECASE)
        self.assertTrue(
            any(
                re.search(r'\brel=["\']stylesheet["\']', tag, flags=re.IGNORECASE)
                and re.search(r'\bhref=["\']/admin/[^"\']+\.css["\']', tag, flags=re.IGNORECASE)
                for tag in link_tags
            ),
            "/admin HTML 应通过 <link rel=\"stylesheet\" ... href=\"/admin/...\"> 加载样式",
        )

        web_src = pathlib.Path(__file__).resolve().parents[1] / "web" / "src"
        if web_src.is_dir():
            for src_file in sorted(p for p in web_src.rglob("*") if p.is_file() and p.suffix in (".ts", ".vue")):
                with self.subTest(source=src_file.relative_to(web_src).as_posix()):
                    src_text = src_file.read_text(encoding="utf-8")
                    for forbidden in ("v-html", "innerHTML", "outerHTML", "insertAdjacentHTML", "document.write", "eval(", "new Function"):
                        self.assertNotIn(forbidden, src_text)

        ui_dir = pathlib.Path(admin_api.UI_DIR)
        js_files = sorted(ui_dir.rglob("*.js"))
        self.assertTrue(js_files, "scripts/ui 下应至少存在一个 .js 文件")
        for module in js_files:
            rel = module.relative_to(ui_dir).as_posix()
            with self.subTest(module=rel):
                st, headers, js = self.req("GET", "/admin/" + rel)
                self.assertEqual(st, 200)
                self.assertIn("application/javascript", headers.get("Content-Type", ""))
                js_text = js.decode("utf-8")
                for forbidden in ("document.write", "eval(", "new Function"):
                    self.assertNotIn(forbidden, js_text)

        self.assertEqual(self.req("GET", "/admin/../mcp_http.py")[0], 404)
        self.assertEqual(self.req("GET", "/admin/%2e%2e/mcp_http.py")[0], 404)
        self.assertEqual(self.req("GET", "/admin/assets/../../admin_api.py")[0], 404)
        self.assertEqual(self.req("GET", "/admin/assets/%2e%2e/%2e%2e/admin_api.py")[0], 404)

    def test_static_ui_nested_assets_and_traversal_security(self):
        tmp_ui = pathlib.Path(self.tmp.name) / "ui"
        assets_dir = tmp_ui / "assets"
        assets_dir.mkdir(parents=True)
        (tmp_ui / "index.html").write_text("<!doctype html><html><body>ok</body></html>", encoding="utf-8")
        (assets_dir / "index-abc123.js").write_text("console.log('ok');\n", encoding="utf-8")
        (assets_dir / "index-abc123.css").write_text("body { margin: 0; }\n", encoding="utf-8")
        (assets_dir / "font.woff2").write_bytes(b"wOF2")
        (assets_dir / "logo.png").write_bytes(b"\x89PNG")
        (assets_dir / "favicon.ico").write_bytes(b"\x00\x00\x01\x00")
        (tmp_ui / ".secret").write_text("secret", encoding="utf-8")
        (assets_dir / ".hidden.js").write_text("secret", encoding="utf-8")

        outside = pathlib.Path(self.tmp.name) / "outside_secret.txt"
        outside.write_text("topsecret", encoding="utf-8")
        escape_link = assets_dir / "escape.js"
        escape_link.symlink_to(outside)
        local_link = assets_dir / "local_link.js"
        local_link.symlink_to(assets_dir / "index-abc123.js")

        with patch.object(admin_api, "UI_DIR", str(tmp_ui)):
            expected_assets = [
                ("/admin/assets/index-abc123.js", "application/javascript"),
                ("/admin/assets/index-abc123.js?v=1", "application/javascript"),
                ("/admin/assets/index-abc123.css", "text/css"),
                ("/admin/assets/font.woff2", "font/woff2"),
                ("/admin/assets/logo.png", "image/png"),
                ("/admin/assets/favicon.ico", "image/x-icon"),
            ]
            for url, expected_ctype in expected_assets:
                with self.subTest(url=url):
                    st, hdrs, _ = self.req("GET", url)
                    self.assertEqual(st, 200)
                    self.assertIn(expected_ctype, hdrs.get("Content-Type", ""))
                    self.assertEqual(hdrs.get("Content-Security-Policy"), admin_api.CSP_HEADER)
                    self.assertEqual(hdrs.get("X-Content-Type-Options"), "nosniff")
                    self.assertEqual(hdrs.get("Referrer-Policy"), "no-referrer")
                    self.assertEqual(hdrs.get("X-Frame-Options"), "DENY")
                    self.assertEqual(hdrs.get("Cache-Control"), "no-cache")

            bad_paths = [
                "/admin/../outside_secret.txt",
                "/admin/%2e%2e/outside_secret.txt",
                "/admin/assets/../../outside_secret.txt",
                "/admin/assets/%2e%2e/%2e%2e/outside_secret.txt",
                "/admin/assets/..%2f..%2foutside_secret.txt",
                "/admin/assets\\index-abc123.js",
                "/admin/assets%5cindex-abc123.js",
                "/admin/assets/index-abc123.js%00.txt",
                "/admin/.secret",
                "/admin/assets/.hidden.js",
                "/admin/assets",
                "/admin/assets/",
                "/admin//index.html",
                "/admin/assets/escape.js",
                "/admin/assets/local_link.js",
            ]
            for bad in bad_paths:
                with self.subTest(bad=bad):
                    self.assertEqual(self.req("GET", bad)[0], 404)

    def test_call_logs_extended_aggregations_and_continuous_hourly_trend(self):
        # 1) Empty state returns complete zeroed structures
        empty = admin_audit.query_call_logs(hours=24)
        self.assertEqual(empty["summary"]["p50_ms"], 0)
        self.assertEqual(empty["summary"]["p99_ms"], 0)
        self.assertEqual(empty["summary"]["active_users"], 0)
        self.assertEqual(empty["summary"]["prod_calls"], 0)
        self.assertEqual(empty["by_env"], [])
        self.assertEqual(
            empty["latency_buckets"],
            [
                {"key": "lt_500", "label": "<500ms", "count": 0},
                {"key": "500_2s", "label": "0.5-2s", "count": 0},
                {"key": "2s_10s", "label": "2-10s", "count": 0},
                {"key": "gt_10s", "label": ">10s", "count": 0},
            ],
        )
        self.assertEqual(empty["trend"], [])

        # 2) Full 24h coverage (with earlier record 3 days ago) -> continuous 25 hourly buckets
        now = datetime.now().replace(minute=30, second=0, microsecond=0)
        until_s = now.strftime("%Y-%m-%dT%H:%M:%S")
        h_old = (now - timedelta(days=3)).strftime("%Y-%m-%dT%H:10:00")
        h_24 = (now - timedelta(hours=24)).strftime("%Y-%m-%dT%H:35:00")
        h_2 = (now - timedelta(hours=2)).strftime("%Y-%m-%dT%H:15:00")
        h_0 = now.strftime("%Y-%m-%dT%H:20:00")
        recs = [
            {"id": "old", "ts": h_old, "tool": "elk_search", "env": "test", "ok": True, "ms": 100, "user": "martin"},
            {"id": "r1", "ts": h_24, "tool": "elk_search", "env": "prod", "ok": True, "ms": 100, "user": "martin"},
            {"id": "r2", "ts": h_24, "tool": "elk_search", "env": "prod", "ok": False, "ms": 499, "user": "bob", "cat": "timeout"},
            {"id": "r3", "ts": h_2, "tool": "elk_trace", "env": "test", "ok": False, "ms": 500, "user": "bob", "cat": "prod_guard"},
            {"id": "r4", "ts": h_2, "tool": "elk_trace", "env": "", "ok": True, "ms": 1999, "user": "alice"},
            {"id": "r5", "ts": h_0, "tool": "code_locate", "env": "uat", "ok": True, "ms": 2000, "user": "martin"},
            {"id": "r6", "ts": h_0, "tool": "code_locate", "env": "uat", "ok": True, "ms": 9999, "user": "martin"},
            {"id": "r7", "ts": h_0, "tool": "code_locate", "env": "prod", "ok": True, "ms": 10000, "user": "martin"},
            {"id": "r8", "ts": h_0, "tool": "code_locate", "env": "test", "ok": False, "ms": 25000, "user": "alice", "cat": "err"},
        ]
        for idx in range(15):
            recs.append({
                "id": "env-%d" % idx,
                "ts": h_0,
                "tool": "elk_envs",
                "env": "env-%d" % idx,
                "ok": True,
                "ms": 50,
                "user": "martin",
            })
        (self.cache / "mcp.log").write_text("\n".join(json.dumps(r) for r in recs) + "\n", encoding="utf-8")

        res_24h = admin_audit.query_call_logs(hours=24, until=until_s)
        self.assertEqual(res_24h["coverage"]["status"], "full")
        self.assertEqual(res_24h["summary"]["total"], 23)
        self.assertEqual(res_24h["summary"]["active_users"], 3)
        # 3 with env=prod + 1 with cat=prod_guard
        self.assertEqual(res_24h["summary"]["prod_calls"], 4)
        self.assertEqual(res_24h["summary"]["p50_ms"], 50)
        self.assertEqual(res_24h["summary"]["p99_ms"], 25000)

        # latency_buckets: 17 lt_500 (100, 499 + 15*50), 2 500_2s (500, 1999), 2 2s_10s (2000, 9999), 2 gt_10s (10000, 25000)
        self.assertEqual([b["count"] for b in res_24h["latency_buckets"]], [17, 2, 2, 2])

        # by_env: max 12, sorted by total desc, prod marked production=True, empty env -> "(未指定)"
        self.assertEqual(len(res_24h["by_env"]), 12)
        env_map = {e["env"]: e for e in res_24h["by_env"]}
        self.assertTrue(env_map["prod"]["production"])
        self.assertEqual(env_map["prod"]["total"], 3)
        self.assertEqual(env_map["prod"]["fail"], 1)
        self.assertFalse(env_map["test"]["production"])
        self.assertIn("(未指定)", env_map)
        self.assertFalse(env_map["(未指定)"]["production"])

        # trend: continuous 25 hourly buckets from (now - 24h) hour to now hour
        self.assertEqual(len(res_24h["trend"]), 25)
        self.assertEqual(res_24h["trend"][0]["bucket"], (now - timedelta(hours=24)).strftime("%m-%d %H:00"))
        self.assertEqual(res_24h["trend"][0]["total"], 2)
        self.assertEqual(res_24h["trend"][0]["ok"], 1)
        self.assertEqual(res_24h["trend"][0]["fail"], 1)
        self.assertEqual(res_24h["trend"][0]["avg_ms"], 299)
        self.assertEqual(res_24h["trend"][1], {
            "bucket": (now - timedelta(hours=23)).strftime("%m-%d %H:00"),
            "total": 0, "ok": 0, "fail": 0, "avg_ms": 0,
        })
        self.assertEqual(res_24h["trend"][-1]["bucket"], now.strftime("%m-%d %H:00"))

        # 3) Partial 24h coverage (earliest_ts 3h ago) must NOT fake earlier 21 hours as 0
        h_3 = (now - timedelta(hours=3)).strftime("%Y-%m-%dT%H:10:00")
        (self.cache / "mcp.log").write_text(
            json.dumps({"id": "p1", "ts": h_3, "tool": "elk_search", "env": "test", "ok": True, "ms": 200, "user": "martin"}) + "\n",
            encoding="utf-8",
        )
        partial_24h = admin_audit.query_call_logs(hours=24, until=until_s)
        self.assertEqual(partial_24h["coverage"]["status"], "partial")
        self.assertEqual(len(partial_24h["trend"]), 4)
        self.assertEqual([b["bucket"] for b in partial_24h["trend"]], [
            (now - timedelta(hours=k)).strftime("%m-%d %H:00") for k in (3, 2, 1, 0)
        ])

        # 4) Daily mode includes ok and avg_ms
        daily = admin_audit.query_call_logs(days=7, until=until_s)
        self.assertEqual(len(daily["trend"]), 1)
        self.assertEqual(daily["trend"][0]["ok"], 1)
        self.assertEqual(daily["trend"][0]["avg_ms"], 200)

    def test_overview_calls_24h_members_tasks_and_storage_summary(self):
        # 1) _lightweight_members_summary (real Tokens, None, and fallback mock)
        mem = admin_overview._lightweight_members_summary(http)
        self.assertEqual(mem, {"total": 3, "enabled": 2, "disabled": 1, "prod": 1, "code": 2, "admin": 1})
        self.assertEqual(
            admin_overview._lightweight_members_summary(SimpleNamespace(TOKENS=None)),
            {"total": 0, "enabled": 0, "disabled": 0, "prod": 0, "code": 0, "admin": 0},
        )
        fallback_http = SimpleNamespace(TOKENS=SimpleNamespace(items=[
            {"name": "a", "prod": True, "admin": True, "code": True},
            {"name": "b", "prod": False, "admin": False, "code": False, "disabled": True},
        ]))
        self.assertEqual(
            admin_overview._lightweight_members_summary(fallback_http),
            {"total": 2, "enabled": 1, "disabled": 1, "prod": 1, "code": 1, "admin": 1},
        )

        # 2) _lightweight_tasks_summary (missing DB, populated DB without calling database(), corrupt DB)
        self.assertEqual(
            admin_overview._lightweight_tasks_summary(),
            {"running": 0, "queued": 0, "success_24h": 0, "failed_24h": 0},
        )
        db_path = self.cache / "admin-tasks.db"
        now_ts = time.time()
        with sqlite3.connect(str(db_path)) as conn:
            conn.execute(
                "CREATE TABLE tasks (id TEXT PRIMARY KEY, kind TEXT, target TEXT, actor TEXT, created REAL, "
                "status TEXT, result TEXT, error TEXT, audit_warning TEXT, checkpoint TEXT)"
            )
            rows = [
                ("t1", "index", "{}", "martin", now_ts - 10, "running"),
                ("t2", "gc", "{}", "martin", now_ts - 20, "queued"),
                ("t3", "doctor", "{}", "martin", now_ts - 100, "success"),
                ("t4", "doctor", "{}", "martin", now_ts - 90000, "success"),
                ("t5", "prepare", "{}", "martin", now_ts - 200, "failed"),
                ("t6", "prepare", "{}", "martin", now_ts - 95000, "failed"),
            ]
            for tid, kind, target, actor, created, status in rows:
                conn.execute("INSERT INTO tasks VALUES (?,?,?,?,?,?,NULL,NULL,NULL,NULL)",
                             (tid, kind, target, actor, created, status))
            conn.commit()
        with patch.object(admin_tasks, "database", side_effect=AssertionError("must not call database()")):
            tsum = admin_overview._lightweight_tasks_summary()
        self.assertEqual(tsum, {"running": 1, "queued": 1, "success_24h": 1, "failed_24h": 1})

        db_path.write_text("not a sqlite db", encoding="utf-8")
        self.assertEqual(
            admin_overview._lightweight_tasks_summary(),
            {"running": 0, "queued": 0, "success_24h": 0, "failed_24h": 0},
        )

        # 3) calls_24h snapshot + storage collect() + GET /api/admin/overview pruning
        now_str = datetime.now().strftime("%Y-%m-%dT%H:%M:%S")
        (self.cache / "mcp.log").write_text(
            json.dumps({"id": "c1", "ts": now_str, "tool": "elk_search", "env": "test", "ok": True, "ms": 120, "user": "martin"}) + "\n",
            encoding="utf-8",
        )
        calls_snap = admin_overview._collect_calls_24h_snapshot()
        for key in ("coverage", "summary", "by_cat", "by_tool", "by_user", "by_env", "latency_buckets", "trend", "slow_calls", "recent_incidents"):
            self.assertIn(key, calls_snap)

        wt_dir = self.cache / "worktrees"
        for i in range(6):
            d = wt_dir / ("repo-wt-%d.stale-1" % i)
            d.mkdir(parents=True)
            (d / "data.bin").write_bytes(b"x" * (100 * (i + 1)))
            old_ts = time.time() - 40 * 86400
            os.utime(d, (old_ts, old_ts))
        (self.cache / "lease").mkdir(parents=True, exist_ok=True)
        (self.cache / "lease" / "orphan-wt.stamp").write_text("1", encoding="utf-8")

        storage_snap = admin_storage.collect()
        self.assertEqual(storage_snap["expired_count"], 6)
        self.assertGreater(storage_snap["reclaimable_bytes"], 0)
        self.assertEqual(len(storage_snap["top_worktrees"]), 5)
        self.assertEqual(storage_snap["top_worktrees"][0]["name"], "repo-wt-5.stale-1")
        self.assertGreaterEqual(storage_snap["runtime_anomaly_count"], 1)

        with patch.object(admin_overview, "_collect_elk_connectivity_snapshot",
                          return_value={"default_env": "test", "total": 1, "non_prod_total": 1, "non_prod_ok": 1, "prod_count": 0, "items": []}):
            st, _, ov = self.req("GET", "/api/admin/overview?refresh=1", token=self.admin_token)
            self.assertEqual(st, 200)
            for _ in range(100):
                st, _, ov = self.req("GET", "/api/admin/overview", token=self.admin_token)
                snaps = ov["snapshots"]
                if snaps["storage"]["data"] and snaps["calls_24h"]["data"] and not snaps["storage"]["refreshing"] and not snaps["calls_24h"]["refreshing"]:
                    break
                time.sleep(0.02)

        self.assertIn("members_summary", ov)
        self.assertIn("tasks_summary", ov)
        st_data = ov["snapshots"]["storage"]["data"]
        self.assertIsNotNone(st_data)
        for kept_key in ("volumes", "expired_count", "reclaimable_bytes", "top_worktrees", "runtime_anomaly_count"):
            self.assertIn(kept_key, st_data)
        for stripped_key in ("worktrees", "repositories", "partitions", "runtime", "errors"):
            self.assertNotIn(stripped_key, st_data)
        c24 = ov["snapshots"]["calls_24h"]["data"]
        self.assertIsNotNone(c24)
        for key in ("by_tool", "by_user", "by_env", "latency_buckets", "trend", "slow_calls"):
            self.assertIn(key, c24)


if __name__ == "__main__":
    unittest.main()
