"""Tests for ELK environment CRUD/disable/test and storage delete snapshot refresh."""
from http.server import BaseHTTPRequestHandler, HTTPServer
import json
import os
import pathlib
import sys
import tempfile
import threading
import time
import unittest
from unittest.mock import patch

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1] / "scripts"))
import test_admin_batch1 as batch1  # noqa: E402
import admin_api  # noqa: E402
import admin_audit  # noqa: E402
import admin_auth  # noqa: E402
import admin_overview  # noqa: E402
import admin_tasks  # noqa: E402
import admin_users  # noqa: E402
import elk_core as core  # noqa: E402
import mcp_http as http  # noqa: E402
import unified_config  # noqa: E402


class AdminElkCrudTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = pathlib.Path(self.tmp.name)
        self.cache = self.root / "cache"
        self.cache.mkdir()
        self.config_path = self.root / "config" / "config.json"
        self.config_path.parent.mkdir()
        self.admin_token = "elk_admin_token_001"
        self.noprod_admin_token = "elk_noprod_admin_002"
        self.config_path.write_text(json.dumps({
            "version": 1,
            "elk": {
                "managed": True,
                "default_env": "test",
                "environments": [
                    {
                        "env": "test",
                        "url": "http://127.0.0.1:19200",
                        "mode": "es",
                        "index": "app-test-*",
                        "username": "reader",
                        "password": "secret-password-1",
                    }
                ],
            },
            "tokens": [
                {"name": "martin", "sha256": http.sha256(self.admin_token), "prod": True, "admin": True, "code": True},
                {"name": "alice", "sha256": http.sha256(self.noprod_admin_token), "prod": False, "admin": True, "code": True},
            ],
        }), encoding="utf-8")

        self.env_patch = patch.dict(os.environ, {
            "ELK_CONFIG_FILE": str(self.config_path),
            "ELK_CODE_CACHE": str(self.cache),
            "ELK_CODE_ROOT": "",
            "ELK_ENVS": "",
            "ELK_ENVIRONMENTS": "",
        }, clear=False)
        self.env_patch.start()
        unified_config.reset_cache()
        admin_users.reset_runtime_state()
        admin_auth.RATE_LIMITER.reset()
        admin_auth.FORBIDDEN_WRITE_LIMITER.reset()
        admin_api.SNAPSHOTS.reset()

        self.tokens_obj = http.Tokens(str(self.config_path))
        self.tokens_patch = patch.object(http, "TOKENS", self.tokens_obj)
        self.tokens_file_patch = patch.object(http, "TOKENS_FILE", str(self.config_path))
        self.no_auth_patch = patch.object(http, "NO_AUTH", False)
        self.admin_ui_patch = patch.object(http, "ADMIN_UI", True)
        self.host_patch = patch.object(http, "HOST", "127.0.0.1")
        for p in (self.tokens_patch, self.tokens_file_patch, self.no_auth_patch, self.admin_ui_patch, self.host_patch):
            p.start()

        self.server = http.HTTPServer(("127.0.0.1", 0), http.Handler)
        self.port = self.server.server_address[1]
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(timeout=3)
        for p in (self.host_patch, self.admin_ui_patch, self.no_auth_patch, self.tokens_file_patch, self.tokens_patch):
            p.stop()
        self.env_patch.stop()
        unified_config.reset_cache()
        admin_users.reset_runtime_state()
        self.tmp.cleanup()

    def call(self, method, path, data=None, token=None):
        status, _, result = batch1.AdminBatch1Tests.req(
            self,
            method,
            "/api/admin/" + path,
            token or self.admin_token,
            {"Origin": "http://127.0.0.1:%d" % self.port},
            data,
        )
        return status, result

    def test_elk_env_crud_disable_masking_and_prod_guard(self):
        # 1. GET listing masks inline password and exposes metadata
        st, listed = self.call("GET", "elk/envs")
        self.assertEqual(st, 200)
        self.assertTrue(listed["writable"])
        self.assertEqual(listed["source"], "unified")
        self.assertEqual(len(listed["items"]), 1)
        item = listed["items"][0]
        self.assertEqual(item["name"], "test")
        self.assertTrue(item["has_secret"])
        self.assertEqual(item["secret_kind"], "inline")
        self.assertEqual(item["secret_ref"], "")
        self.assertNotIn("secret-password-1", json.dumps(listed))

        # 2. POST create new non-prod env uat
        st, created = self.call("POST", "elk/envs", {
            "name": "uat",
            "mode": "kibana",
            "url": "https://kibana-uat.internal",
            "index": "app-uat-*",
            "tier": "staging",
            "aliases": ["预发"],
            "auth_type": "apikey",
            "api_key": "uat-secret-key",
            "is_default": True,
        })
        self.assertEqual(st, 200, created)
        self.assertEqual(created["default_env"], "uat")
        self.assertEqual(created["item"]["tier"], "staging")
        self.assertNotIn("uat-secret-key", json.dumps(created))

        # 3. Non-prod admin cannot create or mutate prod environment
        st, denied = self.call("POST", "elk/envs", {
            "name": "prod",
            "mode": "es",
            "url": "https://es-prod.internal",
            "tier": "prod",
            "production": True,
        }, token=self.noprod_admin_token)
        self.assertEqual(st, 403)
        self.assertIn("prod", denied["error"])

        # Prod admin can create prod env
        st, prod_res = self.call("POST", "elk/envs", {
            "name": "prod",
            "mode": "es",
            "url": "https://es-prod.internal",
            "tier": "prod",
        })
        self.assertEqual(st, 200)
        self.assertTrue(prod_res["item"]["production"])

        # Non-prod admin cannot delete prod env
        st, _ = self.call("DELETE", "elk/envs/prod", {}, token=self.noprod_admin_token)
        self.assertEqual(st, 403)

        # 4. PATCH edit test without sending password keeps existing password
        st, updated = self.call("PATCH", "elk/envs/test", {
            "mode": "es",
            "url": "http://127.0.0.1:19209",
            "index": "app-test-v2-*",
            "auth_type": "basic",
            "username": "reader2",
        })
        self.assertEqual(st, 200, updated)
        raw_doc = unified_config.load()
        test_raw = next(r for r in raw_doc["elk"]["environments"] if r["env"] == "test")
        self.assertEqual(test_raw["password"], "secret-password-1")
        self.assertEqual(test_raw["username"], "reader2")

        # 5. Disable uat -> excluded from load_config(), elk_envs tool, and get_env()
        st, dis = self.call("PATCH", "elk/envs/uat", {"disabled": True})
        self.assertEqual(st, 200)
        self.assertTrue(dis["item"]["disabled"])

        cfg = core.load_config()
        self.assertNotIn("uat", cfg["environments"])
        self.assertEqual(cfg["default_env"], "test")
        with self.assertRaises(core.ElkError) as ctx:
            core.get_env(cfg, "uat")
        self.assertIn("已被禁用", str(ctx.exception))

        # Still visible in admin listing so user can re-enable
        st, listed_after = self.call("GET", "elk/envs")
        self.assertEqual(st, 200)
        self.assertTrue(any(r["name"] == "uat" and r["disabled"] for r in listed_after["items"]))

        # Re-enable uat
        st, ena = self.call("PATCH", "elk/envs/uat", {"disabled": False})
        self.assertEqual(st, 200)
        self.assertFalse(ena["item"]["disabled"])
        self.assertIn("uat", core.load_config()["environments"])

        # 6. Delete uat (which is default_env) -> switches default_env and keeps working
        st, deleted = self.call("DELETE", "elk/envs/uat", {})
        self.assertEqual(st, 200)
        self.assertTrue(deleted["deleted"])
        self.assertEqual(deleted["default_env"], "test")

        # 7. Delete remaining envs -> config.json stays managed with empty list
        self.assertEqual(self.call("DELETE", "elk/envs/test", {})[0], 200)
        self.assertEqual(self.call("DELETE", "elk/envs/prod", {})[0], 200)
        cfg_empty = core.load_config()
        self.assertEqual(cfg_empty["environments"], {})
        self.assertIsNone(cfg_empty["default_env"])

        # 8. Audit log recorded actions without leaking plaintext secrets
        audit_res = admin_audit.read_admin_audit()["items"]
        actions = {e["action"] for e in audit_res}
        self.assertTrue({"elk.env.create", "elk.env.update", "elk.env.disable", "elk.env.enable", "elk.env.delete"} <= actions)
        audit_dump = json.dumps(audit_res, ensure_ascii=False)
        self.assertNotIn("secret-password-1", audit_dump)
        self.assertNotIn("uat-secret-key", audit_dump)

    def test_elk_env_connectivity_test_endpoint(self):
        class EsMock(BaseHTTPRequestHandler):
            def do_GET(peer):
                peer.send_response(200)
                peer.send_header("Content-Type", "application/json")
                peer.end_headers()
                peer.wfile.write(json.dumps({"cluster_name": "mock-es", "version": {"number": "8.11.0"}}).encode())

            def log_message(peer, *args):
                pass

        with HTTPServer(("127.0.0.1", 0), EsMock) as es:
            worker = threading.Thread(target=es.serve_forever, daemon=True)
            worker.start()
            try:
                st, res = self.call("POST", "elk/envs/test", {
                    "name": "test",
                    "mode": "es",
                    "url": "http://127.0.0.1:%d" % es.server_port,
                    "auth_type": "basic",
                    "username": "reader",
                })
                self.assertEqual(st, 200, res)
                self.assertTrue(res["ok"])
                self.assertIn("mock-es", res["detail"])
            finally:
                es.shutdown()
                worker.join(timeout=3)

    def test_readonly_env_source_rejects_mutation(self):
        with patch.dict(os.environ, {"ELK_ENVS": "demo", "ELK_DEMO_URL": "http://127.0.0.1:9200"}):
            st, listed = self.call("GET", "elk/envs")
            self.assertEqual(st, 200)
            self.assertFalse(listed["writable"])
            self.assertEqual(listed["source"], "env")
            st, err = self.call("POST", "elk/envs", {"name": "extra", "mode": "es", "url": "http://127.0.0.1:9200"})
            self.assertEqual(st, 409)
            self.assertIn("环境变量", err["error"])


class StorageDeleteSnapshotRefreshTests(unittest.TestCase):
    setUp = batch1.AdminBatch1Tests.setUp
    tearDown = batch1.AdminBatch1Tests.tearDown
    req = batch1.AdminBatch1Tests.req

    def call(self, method, path, data=None):
        status, _, result = self.req(
            method,
            "/api/admin/" + path,
            self.admin_token,
            {"Origin": "http://127.0.0.1:%d" % self.port},
            data,
        )
        return status, result

    def test_delete_worktree_evicts_snapshot_and_pending_force_refresh_reruns(self):
        root = self.cache / "worktrees"
        wt = root / "demo.stale-1"
        wt.mkdir(parents=True)

        # Populate initial snapshot
        for _ in range(100):
            st, snap = self.call("GET", "storage")
            self.assertEqual(st, 200)
            if snap["data"] is not None and not snap["refreshing"]:
                break
            time.sleep(0.02)
        items = snap["data"]["worktrees"]
        self.assertEqual([i["name"] for i in items], ["demo.stale-1"])

        # Delete worktree -> immediately evicted from cached storage snapshot
        st, del_res = self.call("DELETE", "storage/worktree", {
            "name": "demo.stale-1",
            "version": items[0]["version"],
        })
        self.assertEqual(st, 200, del_res)
        self.assertTrue(del_res["deleted"])

        st, snap_after = self.call("GET", "storage")
        self.assertEqual(st, 200)
        self.assertEqual(snap_after["data"]["worktrees"], [])

        # Verify SnapshotManager queues a follow-up scan if force=True arrives during an active scan
        entered, release = threading.Event(), threading.Event()
        calls = 0
        orig_fn = admin_overview.SNAPSHOTS._slots["storage"]["fn"]

        def slow_collect():
            nonlocal calls
            calls += 1
            if calls == 1:
                entered.set()
                release.wait(3)
            return orig_fn()

        try:
            admin_overview.SNAPSHOTS._slots["storage"]["fn"] = slow_collect
            admin_overview.SNAPSHOTS.reset()
            self.call("GET", "storage?refresh=1")
            self.assertTrue(entered.wait(2))
            # While first scan is still running, force another refresh
            self.call("GET", "storage?refresh=1")
            release.set()
            for _ in range(100):
                _, s = self.call("GET", "storage")
                if not s["refreshing"]:
                    break
                time.sleep(0.02)
            self.assertGreaterEqual(calls, 2)
        finally:
            release.set()
            admin_overview.SNAPSHOTS._slots["storage"]["fn"] = orig_fn
