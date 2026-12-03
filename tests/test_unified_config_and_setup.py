"""Tests for unified config.json management, legacy migration, and first-visit Web Setup Token flow."""
from http.client import HTTPConnection
import json
import os
import pathlib
import subprocess
import sys
import tempfile
import threading
import unittest
from unittest.mock import patch

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1] / "scripts"))
import admin_auth  # noqa: E402
import admin_users  # noqa: E402
import code_core  # noqa: E402
import elk_core  # noqa: E402
import envfile  # noqa: E402
import gitlab_auth  # noqa: E402
import mcp_http as http  # noqa: E402
import repo_sync  # noqa: E402
import unified_config  # noqa: E402


def _extract_cookie_value(set_cookie_hdr, name="elk_admin_session"):
    if not set_cookie_hdr:
        return ""
    first = set_cookie_hdr.split(";", 1)[0].strip()
    if first.startswith(name + "="):
        return first[len(name) + 1:]
    return ""


class UnifiedConfigUnitTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = pathlib.Path(self.tmp.name)
        self.cache = self.root / "cache"
        self.cache.mkdir()
        self.config_path = self.root / "config" / "config.json"
        self.config_path.parent.mkdir()
        unified_config.reset_cache()
        admin_users.reset_runtime_state()

    def tearDown(self):
        unified_config.reset_cache()
        admin_users.reset_runtime_state()
        self.tmp.cleanup()

    def test_unified_config_loads_all_sections_and_hashes_plain_admin_password(self):
        self.config_path.write_text(json.dumps({
            "version": 1,
            "elk": {
                "default_env": "test",
                "environments": [
                    {"env": "test", "url": "https://kibana.internal", "mode": "kibana", "index": "logs-*"}
                ],
            },
            "http": {
                "host": "127.0.0.1",
                "port": 9876,
                "admin_origin": "https://console.internal",
                "admin_session_ttl": 7200,
                "trusted_proxies": ["10.0.0.0/8"],
                "disabled_tools": ["code_prepare"],
                "gitnexus_mcp": True,
            },
            "code": {
                "roots": [str(self.root / "repos")],
                "cache": str(self.cache),
                "fetch_ttl": 120,
                "auto_index": False,
                "service_map": {"orders": "order-service"},
            },
            "admin_users": [
                {"username": "secadmin", "password": "PlainInitPassword1", "prod": True, "code": True}
            ],
            "gitlab": {
                "url": "https://gitlab.internal",
                "token": "glpat-secret",
                "groups": "backend,platform",
                "interval": 900,
                "jobs": 2,
            },
        }), encoding="utf-8")

        env = {
            "ELK_CONFIG_FILE": str(self.config_path),
            "ELK_CODE_CACHE": str(self.cache),
            "ELK_ENVS": "",
            "ELK_ENVIRONMENTS": "",
            "ELK_MODE": "",
            "ELK_DEFAULT_ENV": "",
        }
        with patch.dict(os.environ, env, clear=False):
            elk_cfg = elk_core.load_config()
            self.assertEqual(elk_cfg["default_env"], "test")
            self.assertEqual(elk_cfg["environments"]["test"]["kibana_url"], "https://kibana.internal")

            ccfg = code_core.load_code_config()
            self.assertEqual(ccfg["fetch_ttl"], 120)
            self.assertFalse(ccfg["auto_index"])
            self.assertEqual(ccfg["service_map"], {"orders": "order-service"})

            gcfg = gitlab_auth.load()
            self.assertEqual(gcfg["url"], "https://gitlab.internal")
            self.assertEqual(gcfg["token"], "glpat-secret")
            scfg = repo_sync.load_sync_config()
            self.assertEqual(scfg["groups"], ["backend", "platform"])
            self.assertEqual(scfg["interval"], 900)
            self.assertEqual(scfg["jobs"], 2)

            http_settings = unified_config.get_http_settings()
            self.assertEqual(http_settings["port"], 9876)
            self.assertEqual(http_settings["admin_session_ttl"], 7200)
            self.assertEqual(http_settings["disabled_tools"], {"code_prepare"})
            self.assertTrue(http_settings["gitnexus_mcp"])

            # Plain password inside config.json is automatically converted to hash & rewritten
            user, reason, _ = admin_users.authenticate_password("secadmin", "PlainInitPassword1")
            self.assertEqual(reason, "ok")
            self.assertEqual(user["name"], "secadmin")
            persisted = json.loads(self.config_path.read_text(encoding="utf-8"))
            self.assertNotIn("password", persisted["admin_users"][0])
            self.assertTrue(persisted["admin_users"][0]["password_hash"].startswith(("scrypt$", "pbkdf2_sha256$")))
            if os.name != "nt":
                self.assertEqual(self.config_path.stat().st_mode & 0o777, 0o600)

    def test_legacy_files_migrate_automatically_into_config_json(self):
        legacy_envs = self.root / "envs.json"
        legacy_envs.write_text(json.dumps({
            "default_env": "prod",
            "environments": [{"env": "prod", "url": "https://es.prod", "mode": "es", "production": True}],
        }), encoding="utf-8")
        legacy_tokens = self.root / "tokens.json"
        legacy_tokens.write_text(json.dumps({
            "tokens": [{"name": "alice", "sha256": "a" * 64, "prod": False, "admin": False}]
        }), encoding="utf-8")
        (self.root / "tokens.json.key").write_text("dummy-fernet-key\n", encoding="utf-8")
        legacy_users = self.root / "admin_users.json"
        legacy_users.write_text(json.dumps({
            "users": [{"username": "admin", "password_hash": admin_users.hash_password("AdminPass123")}]
        }), encoding="utf-8")
        (self.cache / "gitlab-sources.json").write_text(json.dumps([
            {"id": "src1", "name": "core", "url": "https://git.internal", "groups": "core", "token": "glpat-1"}
        ]), encoding="utf-8")

        env = {
            "ELK_CONFIG_FILE": str(self.config_path),
            "ELK_CONFIG": str(legacy_envs),
            "ELK_HTTP_TOKENS_FILE": str(legacy_tokens),
            "ELK_ADMIN_USERS_FILE": str(legacy_users),
            "ELK_CODE_CACHE": str(self.cache),
        }
        migrated = unified_config.ensure_migrated(environ=env)
        self.assertTrue(migrated)
        self.assertTrue(self.config_path.exists())
        doc = unified_config.load(environ=env)
        self.assertEqual(doc["elk"]["default_env"], "prod")
        self.assertEqual(doc["tokens"][0]["name"], "alice")
        self.assertEqual(doc["member_token_key"], "dummy-fernet-key")
        self.assertEqual(doc["admin_users"][0]["username"], "admin")
        self.assertEqual(doc["gitlab"]["sources"][0]["id"], "src1")

    def test_env_token_revocation_after_file_migration(self):
        legacy = self.root / "tokens.json"
        legacy.write_text('{"tokens": []}', encoding="utf-8")
        old_users = self.root / "admin_users.json"
        old_users.write_text('{"users": [{"username":"admin"}]}', encoding="utf-8")
        row = {"name": "alice", "sha256": http.sha256("old-secret")}
        env = {"ELK_CONFIG_FILE": str(self.config_path), "ELK_HTTP_TOKENS_FILE": str(legacy),
               "ELK_HTTP_TOKENS": json.dumps([row])}
        self.assertTrue(unified_config.ensure_migrated(env))
        self.assertIsNotNone(http.Tokens(str(self.config_path), static=[row]).lookup("old-secret"))
        self.assertIsNone(http.Tokens(str(self.config_path)).lookup("old-secret"))

    def test_only_private_config_is_gitignored(self):
        root = pathlib.Path(__file__).resolve().parents[1]
        for name, expected in [("config.json", 0), ("config.example.json", 1)]:
            result = subprocess.run(["git", "check-ignore", "--no-index", "-q", "deploy/config/" + name],
                                    cwd=root)
            self.assertEqual(result.returncode, expected, name)

    def test_health_probe_reads_service_endpoint(self):
        import runpy
        root = pathlib.Path(__file__).resolve().parents[1]
        dockerfile = (root / "Dockerfile").read_text()
        command = json.loads(dockerfile.split("HEALTHCHECK", 1)[1].split("CMD ", 1)[1].splitlines()[0])
        self.config_path.write_text(json.dumps({"http": {"port": 9843, "cert": "service.pem"}}))
        env = {"ELK_CONFIG_FILE": str(self.config_path), "ELK_HTTP_PORT": "8765"}
        with patch.dict(os.environ, env, clear=True), patch("urllib.request.urlopen") as probe:
            self.assertEqual(command, ["python", "/app/scripts/http_health.py"])
            with patch.object(sys, "argv", command[1:]):
                runpy.run_path(str(root / "scripts/http_health.py"), run_name="__main__")
            self.assertEqual(probe.call_args.args[0], "https://127.0.0.1:9843/healthz")

    def test_scheduler_uses_configured_interval(self):
        for seconds in (0, 120):
            with self.subTest(seconds=seconds):
                self.config_path.write_text(json.dumps({"gitlab": {"url": "https://example.org", "interval": seconds}}))
                with patch.dict(os.environ, {"ELK_CONFIG_FILE": str(self.config_path)}, clear=True), \
                     patch.object(repo_sync.threading, "Thread") as thread, \
                     patch.object(repo_sync, "_SCHEDULED", False, create=True), \
                     patch.object(repo_sync, "configured_sources", return_value=[]), \
                     patch.object(repo_sync._TRIGGER, "wait", side_effect=[True, StopIteration]) as wait:
                    self.assertEqual(repo_sync.load_sync_config()["interval"], seconds)
                    repo_sync.start_scheduler(None, lambda msg: None)
                    with self.assertRaises(StopIteration):
                        thread.call_args.kwargs["target"]()
                    self.assertEqual([c.args[0] for c in wait.call_args_list],
                                     [15, seconds] if seconds else [None, None])

    def test_argv_config_flag_and_hash_password_cli(self):
        with patch.object(sys, "argv", ["mcp_http.py", "--config", str(self.config_path)]):
            with patch.dict(os.environ, {}, clear=False):
                os.environ.pop("ELK_CONFIG_FILE", None)
                envfile.apply_from_argv()
                self.assertEqual(os.environ["ELK_CONFIG_FILE"], os.path.abspath(str(self.config_path)))
                self.assertEqual(sys.argv, ["mcp_http.py"])

        script = pathlib.Path(__file__).resolve().parents[1] / "scripts" / "mcp_http.py"
        proc = subprocess.run(
            [sys.executable, str(script), "admin-user", "hash-password", "--password", "CliHashPass123"],
            capture_output=True, text=True, check=True,
        )
        hashed = proc.stdout.strip()
        self.assertTrue(admin_users.verify_password("CliHashPass123", hashed))


class UnifiedConfigWebSetupIntegrationTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = pathlib.Path(self.tmp.name)
        self.cache = self.root / "cache"
        self.cache.mkdir()
        self.config_path = self.root / "config" / "config.json"
        self.config_path.parent.mkdir()
        self.config_path.write_text(json.dumps({
            "version": 1,
            "elk": {"default_env": "test", "environments": [{"env": "test", "url": "http://127.0.0.1:9200", "mode": "es"}]},
            "http": {"host": "127.0.0.1"},
            "admin_users": [],
            "tokens": [],
            "gitlab": {"sources": []},
        }), encoding="utf-8")

        unified_config.reset_cache()
        admin_users.reset_runtime_state()
        admin_auth.RATE_LIMITER.reset()
        admin_auth.FORBIDDEN_WRITE_LIMITER.reset()

        self.env_patch = patch.dict(os.environ, {
            "ELK_CONFIG_FILE": str(self.config_path),
            "ELK_CODE_CACHE": str(self.cache),
            "ELK_CODE_ROOT": str(self.root / "repos"),
        })
        self.env_patch.start()
        (self.root / "repos").mkdir()

        self.tokens_patch = patch.object(http, "TOKENS", http.Tokens(str(self.config_path)))
        self.tokens_file_patch = patch.object(http, "TOKENS_FILE", str(self.config_path))
        self.tokens_env_patch = patch.object(http, "TOKENS_ENV", "")
        self.host_patch = patch.object(http, "HOST", "127.0.0.1")
        self.no_auth_patch = patch.object(http, "NO_AUTH", False)
        self.tokens_patch.start()
        self.tokens_file_patch.start()
        self.tokens_env_patch.start()
        self.host_patch.start()
        self.no_auth_patch.start()

        self.server = http.ThreadingHTTPServer(("127.0.0.1", 0), http.Handler)
        self.port = self.server.server_address[1]
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()
        self.thread.join()
        self.no_auth_patch.stop()
        self.host_patch.stop()
        self.tokens_env_patch.stop()
        self.tokens_file_patch.stop()
        self.tokens_patch.stop()
        self.env_patch.stop()
        unified_config.reset_cache()
        admin_users.reset_runtime_state()
        self.tmp.cleanup()

    def req(self, method, path, body=None, headers=None):
        conn = HTTPConnection("127.0.0.1", self.port, timeout=5)
        try:
            hdrs = {"Origin": f"http://127.0.0.1:{self.port}"}
            payload = None
            if body is not None:
                payload = json.dumps(body).encode("utf-8")
                hdrs["Content-Type"] = "application/json"
            if headers:
                hdrs.update(headers)
            conn.request(method, path, body=payload, headers=hdrs)
            res = conn.getresponse()
            raw = res.read()
            res_hdrs = {k: v for k, v in res.getheaders()}
            return res.status, res_hdrs, json.loads(raw) if raw else {}
        finally:
            conn.close()

    def test_first_visit_web_setup_and_single_file_persistence(self):
        setup_token = admin_users.ensure_setup_token(http_mod=http)
        self.assertTrue(setup_token and len(setup_token) >= 24)

        # 1. /auth/status reflects unconfigured state & writable config.json
        st, _, status_body = self.req("GET", "/api/admin/auth/status")
        self.assertEqual(st, 200)
        self.assertFalse(status_body["configured"])
        self.assertTrue(status_body["setup_required"])
        self.assertTrue(status_body["write_enabled"])
        self.assertEqual(status_body["config_storage"]["path"], str(self.config_path))

        # 2. Untrusted origin rejected
        st_org, _, _ = self.req("POST", "/api/admin/auth/setup",
                                body={"setup_token": setup_token, "username": "admin", "password": "SetupStrongPass1"},
                                headers={"Origin": "https://evil.example"})
        self.assertEqual(st_org, 403)

        # 3. Wrong setup token rejected (403) and rate-limited on repeated attempts
        st_bad, _, _ = self.req("POST", "/api/admin/auth/setup",
                                body={"setup_token": "wrong-token", "username": "admin", "password": "SetupStrongPass1"})
        self.assertEqual(st_bad, 403)

        # 4. Weak password rejected (400)
        st_weak, _, _ = self.req("POST", "/api/admin/auth/setup",
                                 body={"setup_token": setup_token, "username": "admin", "password": "short"})
        self.assertEqual(st_weak, 400)

        # 5. Valid setup succeeds, sets session cookie, writes to config.json, invalidates setup token
        st_ok, hdrs_ok, setup_body = self.req(
            "POST", "/api/admin/auth/setup",
            body={"setup_token": setup_token, "username": "admin", "password": "SetupStrongPass1"},
        )
        self.assertEqual(st_ok, 200)
        self.assertEqual(setup_body["user"]["name"], "admin")
        self.assertEqual(setup_body["auth_mode"], "session")
        self.assertFalse(setup_body["must_change_password"])
        sid = _extract_cookie_value(hdrs_ok.get("Set-Cookie", ""))
        self.assertTrue(sid)

        # 6. Subsequent setup attempt is blocked with 409 Conflict
        st_dup, _, _ = self.req("POST", "/api/admin/auth/setup",
                                body={"setup_token": setup_token, "username": "hacker", "password": "SetupStrongPass1"})
        self.assertEqual(st_dup, 409)

        # 7. Create a member token via admin API -> written into the SAME config.json (alongside member_token_key)
        cookie_hdr = {"Cookie": "elk_admin_session=" + sid}
        st_m, _, m_body = self.req("POST", "/api/admin/tokens",
                                   body={"name": "alice", "prod": False, "admin": False, "code": True},
                                   headers=cookie_hdr)
        self.assertEqual(st_m, 200)
        self.assertTrue(m_body["applied"])
        alice_plain = m_body["token"]
        self.assertIsNotNone(http.TOKENS.lookup(alice_plain))

        # 8. Reveal alice's token -> decrypted using member_token_key stored in the same config.json
        st_list, _, list_body = self.req("GET", "/api/admin/tokens", headers=cookie_hdr)
        self.assertEqual(st_list, 200)
        alice_ver = list_body["items"][0]["version"]
        st_rev, _, rev_body = self.req("POST", "/api/admin/tokens/alice/reveal",
                                       body={"version": alice_ver}, headers=cookie_hdr)
        self.assertEqual(st_rev, 200)
        self.assertEqual(rev_body["token"], alice_plain)

        # 9. Verify everything lives inside the single config.json file
        saved = json.loads(self.config_path.read_text(encoding="utf-8"))
        self.assertEqual(saved["admin_users"][0]["username"], "admin")
        self.assertEqual(saved["tokens"][0]["name"], "alice")
        self.assertTrue(saved["member_token_key"])
        self.assertEqual(saved["elk"]["default_env"], "test")
