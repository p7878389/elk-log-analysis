"""Tests for admin username/password auth, SQLite sessions, rate limiting, member compatibility, and CLI."""
import hashlib
from http.client import HTTPConnection
import json
import os
import pathlib
import sqlite3
import subprocess
import sys
import tempfile
import time
import unittest
from types import SimpleNamespace
from unittest.mock import patch

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1] / "scripts"))
import test_admin_batch1 as batch1
import admin_audit
import admin_auth
import admin_users
import mcp_http as http


def _extract_cookie_value(set_cookie_hdr, name="elk_admin_session"):
    if not set_cookie_hdr:
        return ""
    first = set_cookie_hdr.split(";", 1)[0].strip()
    if first.startswith(name + "="):
        return first[len(name) + 1:]
    return ""


class AdminUsersUnitTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.cache = pathlib.Path(self.tmp.name) / "cache"
        self.cache.mkdir()
        self.users_path = pathlib.Path(self.tmp.name) / "admin_users.json"
        self.env = {
            "ELK_CODE_CACHE": str(self.cache),
            "ELK_ADMIN_USERS_FILE": str(self.users_path),
        }
        admin_users.reset_runtime_state()

    def tearDown(self):
        admin_users.reset_runtime_state()
        self.tmp.cleanup()

    def test_scrypt_and_pbkdf2_fallback_and_policy(self):
        # Policy checks
        self.assertIsNotNone(admin_users.validate_password_policy("short1a"))
        self.assertIsNotNone(admin_users.validate_password_policy("abcdefghijk"))
        self.assertIsNotNone(admin_users.validate_password_policy("12345678901"))
        self.assertIsNone(admin_users.validate_password_policy("StrongPass123"))

        # Generated password always passes policy
        gen = admin_users.generate_initial_password(16)
        self.assertEqual(len(gen), 16)
        self.assertIsNone(admin_users.validate_password_policy(gen))

        # Scrypt hash format & verify (mock scrypt if platform LibreSSL lacks hashlib.scrypt)
        if callable(getattr(hashlib, "scrypt", None)):
            h_scrypt = admin_users.hash_password("StrongPass123")
            self.assertTrue(h_scrypt.startswith("scrypt$16384$8$1$"))
            self.assertTrue(admin_users.verify_password("StrongPass123", h_scrypt))
            self.assertFalse(admin_users.verify_password("WrongPass123", h_scrypt))
        else:
            def fake_scrypt(password, *, salt, n, r, p, dklen):
                return hashlib.pbkdf2_hmac("sha256", password, salt + b"%d:%d:%d" % (n, r, p), 1000, dklen=dklen)
            with patch.object(hashlib, "scrypt", fake_scrypt, create=True):
                h_scrypt = admin_users.hash_password("StrongPass123")
                self.assertTrue(h_scrypt.startswith("scrypt$16384$8$1$"))
                self.assertTrue(admin_users.verify_password("StrongPass123", h_scrypt))
                self.assertFalse(admin_users.verify_password("WrongPass123", h_scrypt))
        self.assertFalse(admin_users.verify_password("StrongPass123", "malformed$hash"))

        # PBKDF2 fallback when hashlib.scrypt unavailable
        with patch.object(hashlib, "scrypt", None, create=True):
            h_pbkdf2 = admin_users.hash_password("FallbackPass99")
            self.assertTrue(h_pbkdf2.startswith("pbkdf2_sha256$600000$"))
            self.assertTrue(admin_users.verify_password("FallbackPass99", h_pbkdf2))
            self.assertFalse(admin_users.verify_password("WrongPass99", h_pbkdf2))
        # PBKDF2 hashes still verify outside the patch
        self.assertTrue(admin_users.verify_password("FallbackPass99", h_pbkdf2))

    def test_env_bootstrap_plain_and_hash_and_idempotence(self):
        # 1) Plain password bootstrap
        env_plain = dict(self.env, ELK_ADMIN_USERNAME="rootadmin", ELK_ADMIN_PASSWORD="Bootstrap1234")
        created = admin_users.ensure_bootstrap(environ=env_plain)
        self.assertEqual(created, "rootadmin")
        self.assertTrue(self.users_path.exists())
        if os.name != "nt":
            self.assertEqual(self.users_path.stat().st_mode & 0o777, 0o600)
        raw_text = self.users_path.read_text(encoding="utf-8")
        self.assertNotIn("Bootstrap1234", raw_text)
        user, reason, _ = admin_users.authenticate_password("rootadmin", "Bootstrap1234", environ=env_plain)
        self.assertEqual(reason, "ok")
        self.assertEqual(user["name"], "rootadmin")
        self.assertTrue(user["prod"])
        self.assertTrue(user["code"])
        self.assertFalse(user["must_change_password"])

        # Idempotent: second call with different env does NOT overwrite existing file
        env_other = dict(self.env, ELK_ADMIN_USERNAME="other", ELK_ADMIN_PASSWORD="OtherPassword99")
        self.assertIsNone(admin_users.ensure_bootstrap(environ=env_other))
        self.assertIsNone(admin_users.get_user("other", environ=env_other))

        # 2) Pre-hashed password bootstrap
        self.users_path.unlink()
        pre_hash = admin_users.hash_password("HashedSecret99")
        env_hash = dict(self.env, ELK_ADMIN_PASSWORD_HASH=pre_hash)
        self.assertEqual(admin_users.ensure_bootstrap(environ=env_hash), "admin")
        user2, reason2, _ = admin_users.authenticate_password("admin", "HashedSecret99", environ=env_hash)
        self.assertEqual(reason2, "ok")
        self.assertEqual(user2["name"], "admin")

    def test_reset_preserves_access_and_disabled_state(self):
        admin_users.set_user_password("limited", password="InitialPass123", prod=False,
                                      code=False, disabled=True, environ=self.env)
        with patch.dict(os.environ, self.env):
            http._cli_admin_user(["reset-password", "limited", "--password", "ChangedPass456"])
        user = admin_users.get_user("limited", environ=self.env)
        self.assertEqual((user["prod"], user["code"], user["disabled"]), (False, False, True))

    def test_reset_invalidates_sessions_when_cleanup_fails(self):
        admin_users.set_user_password("admin", password="InitialPass123", environ=self.env)
        sid, _, _ = admin_users.create_session("admin", environ=self.env)
        self.assertIsNotNone(admin_users.verify_session(sid, environ=self.env)[0])
        with patch.object(admin_users, "revoke_all_sessions", side_effect=sqlite3.OperationalError("locked")):
            admin_users.set_user_password("admin", password="ChangedPass456", environ=self.env)
        self.assertIsNone(admin_users.verify_session(sid, environ=self.env)[0])
        user, reason, _ = admin_users.authenticate_password("admin", "ChangedPass456", environ=self.env)
        self.assertEqual(reason, "ok")
        fresh, _, _ = admin_users.create_session("admin", session_version=user["session_version"], environ=self.env)
        self.assertIsNotNone(admin_users.verify_session(fresh, environ=self.env)[0])

    def test_session_store_sha256_only_wal_and_expiry(self):
        admin_users.set_user_password("admin", password="InitialPass123", environ=self.env)
        plain, digest, ttl = admin_users.create_session("admin", ip="127.0.0.1", user_agent="pytest", ttl=600, environ=self.env, now=1000.0)
        self.assertEqual(ttl, 600)
        self.assertEqual(digest, hashlib.sha256(plain.encode("utf-8")).hexdigest())

        db_path = pathlib.Path(admin_users.sessions_db_path(self.env))
        self.assertTrue(db_path.exists())
        if os.name != "nt":
            self.assertEqual(db_path.stat().st_mode & 0o777, 0o600)
        with sqlite3.connect(str(db_path)) as conn:
            mode = conn.execute("PRAGMA journal_mode").fetchone()[0]
            self.assertEqual(mode.lower(), "wal")
            rows = conn.execute("SELECT token_sha256, username FROM admin_sessions").fetchall()
            self.assertEqual(rows, [(digest, "admin")])
            self.assertNotIn(plain, json.dumps(rows))

        # Valid before expiry
        u, sid = admin_users.verify_session(plain, environ=self.env, now=1200.0)
        self.assertIsNotNone(u)
        self.assertEqual(sid, digest)
        self.assertEqual(u["auth_mode"], "session")

        # Expired after 1600.0
        u_exp, _ = admin_users.verify_session(plain, environ=self.env, now=1601.0)
        self.assertIsNone(u_exp)


class AdminAuthSessionHttpTests(unittest.TestCase):
    setUp = batch1.AdminBatch1Tests.setUp
    tearDown = batch1.AdminBatch1Tests.tearDown
    req = batch1.AdminBatch1Tests.req

    def origin_hdrs(self, extra=None):
        hdrs = {"Origin": "http://127.0.0.1:%d" % self.port}
        if extra:
            hdrs.update(extra)
        return hdrs

    def _reset_users_state(self):
        admin_users.reset_runtime_state()
        admin_auth.RATE_LIMITER.reset()

    def test_auth_status_and_unconfigured_login(self):
        self._reset_users_state()
        st, _, status_body = self.req("GET", "/api/admin/auth/status")
        self.assertEqual(st, 200)
        self.assertFalse(status_body["configured"])
        self.assertEqual(status_body["session_ttl_sec"], 28800)
        self.assertTrue(status_body["server_version"])

        st, _, body = self.req("POST", "/api/admin/auth/login", headers=self.origin_hdrs(),
                               body={"username": "admin", "password": "SomePassword1"})
        self.assertEqual(st, 503)
        self.assertIn("尚未配置管理员账号", body["error"])

    def test_login_cookie_me_fields_logout_and_secure_flag(self):
        self._reset_users_state()
        admin_users.set_user_password("admin", password="AdminPassword1", http_mod=http)

        st, _, status_body = self.req("GET", "/api/admin/auth/status")
        self.assertEqual(st, 200)
        self.assertTrue(status_body["configured"])

        with patch.object(http, "GITNEXUS", True):
            st, hdrs, login_body = self.req(
                "POST", "/api/admin/auth/login",
                headers=self.origin_hdrs(),
                body={"username": "admin", "password": "AdminPassword1"},
            )
            self.assertEqual(st, 200, login_body)
            set_cookie = hdrs.get("Set-Cookie", "")
            self.assertIn("elk_admin_session=", set_cookie)
            self.assertIn("HttpOnly", set_cookie)
            self.assertIn("SameSite=Strict", set_cookie)
            self.assertIn("Path=/", set_cookie)
            self.assertIn("Max-Age=28800", set_cookie)
            self.assertNotIn("Secure", set_cookie)
            sid = _extract_cookie_value(set_cookie)
            self.assertTrue(len(sid) >= 32)

            # Login returns full /api/admin/me payload
            self.assertEqual(login_body["user"]["name"], "admin")
            self.assertTrue(login_body["user"]["admin"])
            self.assertEqual(login_body["auth_mode"], "session")
            self.assertFalse(login_body["must_change_password"])
            self.assertEqual(login_body["session_ttl_sec"], 28800)
            self.assertEqual(login_body["mcp_base_url"], "http://127.0.0.1:%d" % self.port)
            self.assertTrue(login_body["gitnexus_enabled"])

            # Cookie works on GET /api/admin/me
            st, _, me = self.req("GET", "/api/admin/me", headers={"Cookie": "elk_admin_session=" + sid})
            self.assertEqual(st, 200)
            self.assertEqual(me["auth_mode"], "session")
            self.assertEqual(me["user"]["name"], "admin")
            self.assertTrue(me["gitnexus_enabled"])

            # mcp_base_url priority: ELK_DOMAIN > ELK_HTTP_ADMIN_ORIGIN > Host
            with patch.dict(os.environ, {"ELK_HTTP_ADMIN_ORIGIN": "https://console.internal:8443/,http://other.local"}):
                st, _, me_org = self.req("GET", "/api/admin/me", headers={"Cookie": "elk_admin_session=" + sid})
                self.assertEqual(st, 200)
                self.assertEqual(me_org["mcp_base_url"], "https://console.internal:8443")

            with patch.dict(os.environ, {
                "ELK_DOMAIN": "elk-prod.example.com",
                "ELK_HTTP_ADMIN_ORIGIN": "https://console.internal:8443",
            }):
                st, _, me_dom = self.req("GET", "/api/admin/me", headers={"Cookie": "elk_admin_session=" + sid})
                self.assertEqual(st, 200)
                self.assertEqual(me_dom["mcp_base_url"], "https://elk-prod.example.com")

            # Under ELK_DOMAIN alone, login sets Secure attribute on cookie
            with patch.dict(os.environ, {"ELK_DOMAIN": "elk-prod.example.com"}):
                st_s, hdrs_s, _ = self.req(
                    "POST", "/api/admin/auth/login",
                    headers={"Origin": "https://elk-prod.example.com"},
                    body={"username": "admin", "password": "AdminPassword1"},
                )
                self.assertEqual(st_s, 200)
                self.assertIn("Secure", hdrs_s.get("Set-Cookie", ""))

        # Logout revokes session & clears cookie
        st, hdrs_out, out_body = self.req(
            "POST", "/api/admin/auth/logout",
            headers=self.origin_hdrs({"Cookie": "elk_admin_session=" + sid}),
        )
        self.assertEqual(st, 200)
        self.assertTrue(out_body["ok"])
        self.assertIn("Max-Age=0", hdrs_out.get("Set-Cookie", ""))

        # Old session cookie is rejected with 401
        st, _, _ = self.req("GET", "/api/admin/me", headers={"Cookie": "elk_admin_session=" + sid})
        self.assertEqual(st, 401)

        # Audit recorded login + logout
        audit_actions = [r["action"] for r in admin_audit.read_admin_audit(actor="admin")["items"]]
        self.assertIn("auth.login", audit_actions)
        self.assertIn("auth.logout", audit_actions)

    def test_login_origin_allows_lan_host_and_blocks_cross_site(self):
        self._reset_users_state()
        admin_users.set_user_password("admin", password="LanPassword123", http_mod=http)

        # Non-loopback without ELK_HTTP_ADMIN_ORIGIN: LAN user can still log in with same-host Origin and read GET views
        with patch.object(http, "HOST", "0.0.0.0"):
            # Cross-site Origin rejected with 403
            st_bad, _, _ = self.req(
                "POST", "/api/admin/auth/login",
                headers={"Origin": "https://evil.example.com"},
                body={"username": "admin", "password": "LanPassword123"},
            )
            self.assertEqual(st_bad, 403)
            st_null, _, _ = self.req(
                "POST", "/api/admin/auth/login",
                headers={"Origin": "null"},
                body={"username": "admin", "password": "LanPassword123"},
            )
            self.assertEqual(st_null, 403)

            # Matching Host Origin allowed
            st_ok, hdrs, login_body = self.req(
                "POST", "/api/admin/auth/login",
                headers={"Origin": "http://127.0.0.1:%d" % self.port},
                body={"username": "admin", "password": "LanPassword123"},
            )
            self.assertEqual(st_ok, 200, login_body)
            self.assertFalse(login_body["write_enabled"])
            sid = _extract_cookie_value(hdrs.get("Set-Cookie", ""))

            # Read-only GET works, write POST still 403
            st_get, _, _ = self.req("GET", "/api/admin/overview", headers={"Cookie": "elk_admin_session=" + sid})
            self.assertEqual(st_get, 200)
            st_write, _, _ = self.req(
                "POST", "/api/admin/tokens",
                headers={"Cookie": "elk_admin_session=" + sid, "Origin": "http://127.0.0.1:%d" % self.port},
                body={"name": "alice"},
            )
            self.assertEqual(st_write, 403)

    def test_must_change_password_gate_and_password_change_revokes_other_sessions(self):
        self._reset_users_state()
        admin_users.set_user_password("admin", password="TempPassword1", must_change_password=True, http_mod=http)

        # Two logins (device A and device B)
        st1, hdrs1, b1 = self.req("POST", "/api/admin/auth/login", headers=self.origin_hdrs(),
                                  body={"username": "admin", "password": "TempPassword1"})
        self.assertEqual(st1, 200)
        self.assertTrue(b1["must_change_password"])
        sid_a = _extract_cookie_value(hdrs1.get("Set-Cookie", ""))

        st2, hdrs2, _ = self.req("POST", "/api/admin/auth/login", headers=self.origin_hdrs(),
                                 body={"username": "admin", "password": "TempPassword1"})
        self.assertEqual(st2, 200)
        sid_b = _extract_cookie_value(hdrs2.get("Set-Cookie", ""))

        # Gate blocks business endpoints while allowing /me
        st_ov, _, ov_err = self.req("GET", "/api/admin/overview", headers={"Cookie": "elk_admin_session=" + sid_a})
        self.assertEqual(st_ov, 403)
        self.assertTrue(ov_err.get("must_change_password"))
        st_tok, _, tok_err = self.req("GET", "/api/admin/tokens", headers={"Cookie": "elk_admin_session=" + sid_a})
        self.assertEqual(st_tok, 403)
        self.assertTrue(tok_err.get("must_change_password"))
        st_me, _, me = self.req("GET", "/api/admin/me", headers={"Cookie": "elk_admin_session=" + sid_a})
        self.assertEqual(st_me, 200)
        self.assertTrue(me["must_change_password"])

        # Bearer token cannot call /auth/password
        st_b, _, _ = self.req("POST", "/api/admin/auth/password", token=self.admin_token,
                              headers=self.origin_hdrs(),
                              body={"current_password": "TempPassword1", "new_password": "NewStrongPass9"})
        self.assertEqual(st_b, 403)

        # Weak new password rejected (400)
        st_w, _, _ = self.req("POST", "/api/admin/auth/password",
                              headers=self.origin_hdrs({"Cookie": "elk_admin_session=" + sid_a}),
                              body={"current_password": "TempPassword1", "new_password": "weak"})
        self.assertEqual(st_w, 400)

        # Wrong current password rejected (400, NOT 401 so UI won't log user out)
        st_wrong, _, _ = self.req("POST", "/api/admin/auth/password",
                                  headers=self.origin_hdrs({"Cookie": "elk_admin_session=" + sid_a}),
                                  body={"current_password": "WrongPassword1", "new_password": "NewStrongPass9"})
        self.assertEqual(st_wrong, 400)

        # Valid change password succeeds, clears must_change_password, revokes device B, keeps device A
        st_ok, _, ch_body = self.req("POST", "/api/admin/auth/password",
                                     headers=self.origin_hdrs({"Cookie": "elk_admin_session=" + sid_a}),
                                     body={"current_password": "TempPassword1", "new_password": "NewStrongPass9"})
        self.assertEqual(st_ok, 200)
        self.assertTrue(ch_body["ok"])
        self.assertFalse(ch_body["must_change_password"])

        # Device A can now access /api/admin/overview
        st_ov2, _, _ = self.req("GET", "/api/admin/overview", headers={"Cookie": "elk_admin_session=" + sid_a})
        self.assertEqual(st_ov2, 200)

        # Device B was revoked!
        st_b_after, _, _ = self.req("GET", "/api/admin/me", headers={"Cookie": "elk_admin_session=" + sid_b})
        self.assertEqual(st_b_after, 401)

        # Old password rejected, new password works
        st_old, _, _ = self.req("POST", "/api/admin/auth/login", headers=self.origin_hdrs(),
                                body={"username": "admin", "password": "TempPassword1"})
        self.assertEqual(st_old, 401)
        st_new, _, _ = self.req("POST", "/api/admin/auth/login", headers=self.origin_hdrs(),
                                body={"username": "admin", "password": "NewStrongPass9"})
        self.assertEqual(st_new, 200)

    def test_dual_dimension_login_rate_limiting_and_unauth_me_does_not_burn_limit(self):
        self._reset_users_state()
        admin_users.set_user_password("admin", password="RealPassword123", http_mod=http)

        # Unauthenticated GET /api/admin/me (missing cookie & bearer) 15 times NEVER triggers 429
        for _ in range(15):
            st, _, _ = self.req("GET", "/api/admin/me")
            self.assertEqual(st, 401)
        # Subsequent valid Bearer still gets 200
        self.assertEqual(self.req("GET", "/api/admin/me", token=self.admin_token)[0], 200)

        # Invalid session cookie DOES burn IP rate limiter (10x -> 429)
        for _ in range(10):
            st, hdrs, _ = self.req("GET", "/api/admin/me", headers={"Cookie": "elk_admin_session=forged-cookie-value"})
            self.assertEqual(st, 401)
            self.assertIn("Max-Age=0", hdrs.get("Set-Cookie", ""))
        self.assertEqual(self.req("GET", "/api/admin/me", token=self.admin_token)[0], 429)
        admin_auth.RATE_LIMITER.reset()

        # Login IP dimension: 5 failures across different usernames from same IP -> 6th blocked 429
        for i in range(5):
            st, _, _ = self.req("POST", "/api/admin/auth/login", headers=self.origin_hdrs(),
                                body={"username": "user%d" % i, "password": "WrongPassword1"})
            self.assertEqual(st, 401)
        st_blk, hdrs_blk, blk_body = self.req("POST", "/api/admin/auth/login", headers=self.origin_hdrs(),
                                              body={"username": "admin", "password": "RealPassword123"})
        self.assertEqual(st_blk, 429)
        self.assertTrue(int(hdrs_blk.get("Retry-After", "0")) >= 1)
        self.assertTrue(blk_body.get("retry_after", 0) >= 1)

        # Login username dimension: 5 failures against "admin" from 5 different client IPs -> 6th IP still blocked 429
        admin_users.LOGIN_RATE_LIMITER.reset()
        with patch.dict(os.environ, {"ELK_HTTP_TRUSTED_PROXIES": "127.0.0.1/32"}):
            for i in range(5):
                st, _, _ = self.req(
                    "POST", "/api/admin/auth/login",
                    headers=self.origin_hdrs({"X-Real-IP": "198.51.100.%d" % (i + 1)}),
                    body={"username": "admin", "password": "WrongPassword1"},
                )
                self.assertEqual(st, 401)
            st_u, hdrs_u, body_u = self.req(
                "POST", "/api/admin/auth/login",
                headers=self.origin_hdrs({"X-Real-IP": "198.51.100.99"}),
                body={"username": "admin", "password": "RealPassword123"},
            )
            self.assertEqual(st_u, 429)
            self.assertTrue(int(hdrs_u.get("Retry-After", "0")) >= 1)
            self.assertTrue(body_u.get("retry_after", 0) >= 1)

    def test_disabled_admin_account_rejected_on_login_and_existing_session(self):
        self._reset_users_state()
        admin_users.set_user_password("admin", password="ActivePassword1", http_mod=http)
        st, hdrs, _ = self.req("POST", "/api/admin/auth/login", headers=self.origin_hdrs(),
                               body={"username": "admin", "password": "ActivePassword1"})
        self.assertEqual(st, 200)
        sid = _extract_cookie_value(hdrs.get("Set-Cookie", ""))

        # Disable account in store
        admin_users.set_user_password("admin", password="ActivePassword1", disabled=True, http_mod=http)
        st_me, _, _ = self.req("GET", "/api/admin/me", headers={"Cookie": "elk_admin_session=" + sid})
        self.assertEqual(st_me, 401)
        st_login, _, body = self.req("POST", "/api/admin/auth/login", headers=self.origin_hdrs(),
                                     body={"username": "admin", "password": "ActivePassword1"})
        self.assertEqual(st_login, 403)
        self.assertIn("已停用", body["error"])

    def test_session_admin_member_crud_delegation_and_pure_non_admin_tokens(self):
        self._reset_users_state()
        admin_users.set_user_password("sysadmin", password="SysAdminPass123", prod=True, code=True, http_mod=http)
        admin_users.set_user_password("limited", password="LimitedPass123", prod=False, code=False, http_mod=http)

        st, hdrs, _ = self.req("POST", "/api/admin/auth/login", headers=self.origin_hdrs(),
                               body={"username": "sysadmin", "password": "SysAdminPass123"})
        self.assertEqual(st, 200)
        sid = _extract_cookie_value(hdrs.get("Set-Cookie", ""))
        cookie_origin = self.origin_hdrs({"Cookie": "elk_admin_session=" + sid})

        # Create MCP member via Session Cookie (no Bearer token)
        st, _, created = self.req("POST", "/api/admin/tokens", headers=cookie_origin,
                                  body={"name": "alice", "prod": False, "admin": False, "code": True})
        self.assertEqual(st, 200, created)
        self.assertTrue(created["applied"])
        self.assertTrue(created["token"].startswith("elk_"))
        self.assertEqual(
            set(created["clients"]),
            {"Claude Code", "Codex", "Gemini CLI", "Antigravity", "CC Switch", "Cursor"},
        )
        self.assertIsNotNone(self.tokens_obj.lookup(created["token"]))

        # Rotate & delete member via Session Cookie
        _, _, listing = self.req("GET", "/api/admin/tokens", headers={"Cookie": "elk_admin_session=" + sid})
        by_name = {m["name"]: m["version"] for m in listing["items"]}
        st_rot, _, rotated = self.req("PATCH", "/api/admin/tokens/alice", headers=cookie_origin,
                                      body={"rotate": True, "version": by_name["alice"]})
        self.assertEqual(st_rot, 200, rotated)
        self.assertIsNone(self.tokens_obj.lookup(created["token"]))
        self.assertIsNotNone(self.tokens_obj.lookup(rotated["token"]))

        # Since active system admin exists in admin_users.json, demoting martin (only admin in tokens.json) is allowed!
        st_demote, _, demote_res = self.req("PATCH", "/api/admin/tokens/martin", headers=cookie_origin,
                                            body={"admin": False, "version": by_name["martin"]})
        self.assertEqual(st_demote, 200, demote_res)

        st_del, _, _ = self.req("DELETE", "/api/admin/tokens/alice", headers=cookie_origin)
        self.assertEqual(st_del, 200)

        # Limited session admin cannot grant prod or code
        st_l, hdrs_l, _ = self.req("POST", "/api/admin/auth/login", headers=self.origin_hdrs(),
                                   body={"username": "limited", "password": "LimitedPass123"})
        self.assertEqual(st_l, 200)
        sid_l = _extract_cookie_value(hdrs_l.get("Set-Cookie", ""))
        lim_hdrs = self.origin_hdrs({"Cookie": "elk_admin_session=" + sid_l})
        self.assertEqual(self.req("POST", "/api/admin/tokens", headers=lim_hdrs,
                                  body={"name": "esc1", "prod": True, "code": False})[0], 403)
        self.assertEqual(self.req("POST", "/api/admin/tokens", headers=lim_hdrs,
                                  body={"name": "esc2", "prod": False, "code": True})[0], 403)
        self.assertEqual(self.req("POST", "/api/admin/tokens", headers=lim_hdrs,
                                  body={"name": "ok-sub", "prod": False, "code": False})[0], 200)

        # Even if tokens.json doesn't exist yet, session admin can create the first MCP member
        self.tokens_path.unlink()
        self.tokens_obj._stat_key = None
        st_first, _, first_res = self.req("POST", "/api/admin/tokens", headers=cookie_origin,
                                          body={"name": "brand-new", "prod": False, "code": True})
        self.assertEqual(st_first, 200, first_res)
        self.assertIsNotNone(self.tokens_obj.lookup(first_res["token"]))

    def test_bearer_backward_compatibility(self):
        self._reset_users_state()
        admin_users.set_user_password("sysadmin", password="SysAdminPass123", http_mod=http)
        st, _, me = self.req("GET", "/api/admin/me", token=self.admin_token)
        self.assertEqual(st, 200)
        self.assertEqual(me["auth_mode"], "bearer")
        self.assertFalse(me["must_change_password"])
        self.assertEqual(me["user"]["name"], "martin")

    def test_cli_admin_user_set_reset_list_and_env_file(self):
        script = pathlib.Path(__file__).resolve().parents[1] / "scripts" / "mcp_http.py"
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = pathlib.Path(tmp)
            env_file = tmp_path / ".env"
            users_file = tmp_path / "admin_users.json"
            cache_dir = tmp_path / "cache"
            env_file.write_text(
                "ELK_CODE_CACHE=%s\nELK_ADMIN_USERS_FILE=%s\n" % (cache_dir, users_file),
                encoding="utf-8",
            )
            env = {k: v for k, v in os.environ.items() if not k.startswith("ELK_")}

            # 1) set-password --generate --must-change
            proc = subprocess.run(
                [sys.executable, str(script), "--env-file", str(env_file),
                 "admin-user", "set-password", "admin", "--generate", "--must-change"],
                capture_output=True, text=True, env=env, check=False,
            )
            self.assertEqual(proc.returncode, 0, proc.stderr + proc.stdout)
            gen_lines = [line.strip() for line in proc.stdout.splitlines() if line.startswith("  ") and len(line.strip()) >= 12]
            self.assertEqual(len(gen_lines), 1, proc.stdout)
            gen_pwd = gen_lines[0]
            self.assertTrue(users_file.exists())

            # Verify generated password works & must_change_password=True
            u, reason, _ = admin_users.authenticate_password(
                "admin", gen_pwd, environ={"ELK_ADMIN_USERS_FILE": str(users_file), "ELK_CODE_CACHE": str(cache_dir)},
            )
            self.assertEqual(reason, "ok")
            self.assertTrue(u["must_change_password"])

            # Create a session, then reset-password via CLI and verify session is revoked
            sid, _, _ = admin_users.create_session("admin", environ={"ELK_CODE_CACHE": str(cache_dir)})
            proc_reset = subprocess.run(
                [sys.executable, str(script), "--env-file", str(env_file),
                 "admin-user", "reset-password", "admin", "--password", "CliResetPass99", "--no-prod"],
                capture_output=True, text=True, env=env, check=False,
            )
            self.assertEqual(proc_reset.returncode, 0, proc_reset.stderr + proc_reset.stdout)
            self.assertNotIn("CliResetPass99", proc_reset.stdout)
            u_after, _ = admin_users.verify_session(
                sid, environ={"ELK_ADMIN_USERS_FILE": str(users_file), "ELK_CODE_CACHE": str(cache_dir)},
            )
            self.assertIsNone(u_after)

            u2, reason2, _ = admin_users.authenticate_password(
                "admin", "CliResetPass99",
                environ={"ELK_ADMIN_USERS_FILE": str(users_file), "ELK_CODE_CACHE": str(cache_dir)},
            )
            self.assertEqual(reason2, "ok")
            self.assertFalse(u2["prod"])
            self.assertFalse(u2["must_change_password"])

            # Weak password rejected
            proc_weak = subprocess.run(
                [sys.executable, str(script), "--env-file", str(env_file),
                 "admin-user", "set-password", "admin", "--password", "weak"],
                capture_output=True, text=True, env=env, check=False,
            )
            self.assertNotEqual(proc_weak.returncode, 0)

            # list prints user without password_hash
            proc_list = subprocess.run(
                [sys.executable, str(script), "--env-file", str(env_file), "admin-user", "list"],
                capture_output=True, text=True, env=env, check=False,
            )
            self.assertEqual(proc_list.returncode, 0, proc_list.stderr + proc_list.stdout)
            self.assertIn("admin", proc_list.stdout)
            self.assertNotIn("scrypt$", proc_list.stdout)
            self.assertNotIn("pbkdf2_sha256$", proc_list.stdout)


class McpPublicUrlTests(unittest.TestCase):
    class _Req:
        def __init__(self, headers=None):
            self.headers = headers or {}

    class _HttpMod:
        HOST = "0.0.0.0"
        PORT = 8765

    def test_resolve_mcp_base_url_prefers_host_ip_over_loopback(self):
        req = self._Req({"Host": "127.0.0.1:18765"})
        env = {
            "ELK_HTTP_ADMIN_ORIGIN": "http://127.0.0.1:18765,http://localhost:18765",
            "ELK_HOST_IP": "192.168.10.25",
            "ELK_HTTP_PUBLISH": "0.0.0.0:9765",
        }
        self.assertEqual(
            admin_auth.resolve_mcp_base_url(req, self._HttpMod, server_port=8765, environ=env),
            "http://192.168.10.25:9765",
        )

        # Explicit publish bind IP takes precedence over ELK_HOST_IP
        env_pub = dict(env, ELK_HTTP_PUBLISH="10.20.30.40:8765")
        self.assertEqual(
            admin_auth.resolve_mcp_base_url(req, self._HttpMod, server_port=8765, environ=env_pub),
            "http://10.20.30.40:8765",
        )

        # ELK_MCP_PUBLIC_URL overrides ELK_DOMAIN and ELK_HOST_IP
        env_explicit = dict(env, ELK_DOMAIN="elk.example.com", ELK_MCP_PUBLIC_URL="https://mcp.example.com:8443/")
        self.assertEqual(
            admin_auth.resolve_mcp_base_url(req, self._HttpMod, server_port=8765, environ=env_explicit),
            "https://mcp.example.com:8443",
        )

        # Non-loopback Host header is respected before ELK_HOST_IP
        lan_req = self._Req({"Host": "192.168.10.99:8765"})
        self.assertEqual(
            admin_auth.resolve_mcp_base_url(lan_req, self._HttpMod, server_port=8765, environ={"ELK_HOST_IP": "192.168.10.25"}),
            "http://192.168.10.99:8765",
        )

    def test_container_never_probes_bridge_ip_and_native_wildcard_autodetects(self):
        req = self._Req({"Host": "127.0.0.1:8765"})
        with patch.object(admin_auth, "is_container_env", return_value=True), \
             patch.object(admin_auth, "detect_host_ip", return_value="172.17.0.2") as mock_detect:
            url = admin_auth.resolve_mcp_base_url(req, self._HttpMod, server_port=8765, environ={})
            self.assertEqual(url, "http://127.0.0.1:8765")
            mock_detect.assert_not_called()

        with patch.object(admin_auth, "is_container_env", return_value=False), \
             patch.object(admin_auth, "detect_host_ip", return_value="192.168.1.88"):
            url = admin_auth.resolve_mcp_base_url(req, self._HttpMod, server_port=8765, environ={})
            self.assertEqual(url, "http://192.168.1.88:8765")


class AdminSessionClientsUrlTests(unittest.TestCase):
    setUp = batch1.AdminBatch1Tests.setUp
    tearDown = batch1.AdminBatch1Tests.tearDown
    req = batch1.AdminBatch1Tests.req
    origin_hdrs = AdminAuthSessionHttpTests.origin_hdrs

    def test_token_create_clients_prefers_public_url_over_loopback_origin(self):
        admin_users.reset_runtime_state()
        admin_auth.RATE_LIMITER.reset()
        admin_users.set_user_password("sysadmin", password="SysAdminPass123", prod=True, code=True, http_mod=http)
        st, hdrs, _ = self.req(
            "POST", "/api/admin/auth/login",
            headers=self.origin_hdrs(),
            body={"username": "sysadmin", "password": "SysAdminPass123"},
        )
        self.assertEqual(st, 200)
        sid = _extract_cookie_value(hdrs.get("Set-Cookie", ""))
        with patch.dict(os.environ, {"ELK_HOST_IP": "192.168.50.10"}):
            st_c, _, created = self.req(
                "POST", "/api/admin/tokens",
                headers=self.origin_hdrs({"Cookie": "elk_admin_session=" + sid}),
                body={"name": "lan-user", "prod": False, "admin": False, "code": True},
            )
            self.assertEqual(st_c, 200, created)
            self.assertIn("http://192.168.50.10:%d/mcp" % self.port, created["clients"]["Claude Code"])
            self.assertNotIn("127.0.0.1", created["clients"]["Claude Code"])

    def test_ipv6_wildcard_publish_allows_loopback_write_on_published_port(self):
        http_mod = SimpleNamespace(HOST="0.0.0.0", PORT=8765)
        env = {"ELK_HTTP_PUBLISH": "[::]:9765"}
        for origin, allowed in (("http://[::1]:9765", True),
                                ("http://[::1]:8765", False),
                                ("http://[2001:db8::1]:9765", False)):
            with self.subTest(origin=origin):
                handler = SimpleNamespace(headers={"Origin": origin})
                error = admin_auth.check_write_origin(handler, http_mod, "POST", environ=env)
                self.assertEqual(error is None, allowed, error)

    def test_resolve_admin_origins_derives_from_publish_and_host_ip(self):
        class _HttpMod:
            HOST = "0.0.0.0"
            PORT = 8765

        # Bare 0.0.0.0 without publish remains read-only
        bare = admin_auth.resolve_admin_origins(_HttpMod, server_port=8765, environ={})
        self.assertFalse(bare["write_enabled"])
        self.assertEqual(bare["origins"], [])

        # Default loopback publish enables 127.0.0.1 & localhost writes
        loop_pub = admin_auth.resolve_admin_origins(
            _HttpMod, server_port=8765, environ={"ELK_HTTP_PUBLISH": "127.0.0.1:8765"},
        )
        self.assertTrue(loop_pub["write_enabled"])
        self.assertEqual(loop_pub["source"], "publish")
        self.assertEqual(loop_pub["origins"], ["http://127.0.0.1:8765", "http://localhost:8765"])

        # Wildcard publish + ELK_HOST_IP enables both loopback and LAN IP
        lan_pub = admin_auth.resolve_admin_origins(
            _HttpMod, server_port=8765, environ={"ELK_HTTP_PUBLISH": "9765", "ELK_HOST_IP": "192.168.10.25"},
        )
        self.assertTrue(lan_pub["write_enabled"])
        self.assertEqual(
            lan_pub["origins"],
            ["http://127.0.0.1:9765", "http://localhost:9765", "http://192.168.10.25:9765"],
        )

        # Explicit bind IP publish only enables that IP
        ip_pub = admin_auth.resolve_admin_origins(
            _HttpMod, server_port=8765, environ={"ELK_HTTP_PUBLISH": "10.20.30.40:8765"},
        )
        self.assertTrue(ip_pub["write_enabled"])
        self.assertEqual(ip_pub["origins"], ["http://10.20.30.40:8765"])

        # Explicit ELK_DOMAIN and ELK_HTTP_ADMIN_ORIGIN take precedence over publish
        dom = admin_auth.resolve_admin_origins(
            _HttpMod, server_port=8765,
            environ={"ELK_HTTP_PUBLISH": "8765", "ELK_DOMAIN": "elk.example.com"},
        )
        self.assertEqual(dom["source"], "ELK_DOMAIN")
        self.assertEqual(dom["origins"], ["https://elk.example.com"])


if __name__ == "__main__":
    unittest.main()
