"""Exercise recovery through the real admin HTTP handler and a temporary token store."""
import json
from pathlib import Path
import unittest
from unittest.mock import patch

import test_admin_batch1 as fixture
import admin_users


class MemberCredentialTests(unittest.TestCase):
    setUp = fixture.AdminBatch1Tests.setUp
    tearDown = fixture.AdminBatch1Tests.tearDown
    req = fixture.AdminBatch1Tests.req

    def login(self, name="owner", prod=True, code=True):
        admin_users.set_user_password(name, password="MemberPassword123", prod=prod, code=code,
                                      http_mod=fixture.http)
        self.headers = {"Origin": f"http://127.0.0.1:{self.port}"}
        status, headers, _ = self.req("POST", "/api/admin/auth/login", headers=self.headers,
                                     body={"username": name, "password": "MemberPassword123"})
        self.assertEqual(status, 200)
        self.headers["Cookie"] = headers["Set-Cookie"].split(";")[0]

    def call(self, method, suffix="", body=None, status=200):
        actual, _, result = self.req(method, "/api/admin/tokens" + suffix, headers=self.headers, body=body)
        self.assertEqual(actual, status, result.get("error"))
        return result

    def row(self, name):
        return next(r for r in self.call("GET")["items"] if r["name"] == name)

    def test_create_rotate_and_key_loss(self):
        self.login()
        first = self.call("POST", body={"name": "new"})["token"]
        row = self.row("new")
        self.assertTrue(row["recoverable"])
        self.assertNotIn(first, json.dumps(row))
        version = {"version": row["version"]}
        self.assertEqual(self.call("POST", "/new/reveal", version)["token"], first)
        second = self.call("PATCH", "/new", dict(version, rotate=True))["token"]
        self.assertIsNone(self.tokens_obj.lookup(first))
        self.call("POST", "/new/reveal", version, status=409)
        version = {"version": self.row("new")["version"]}
        self.assertEqual(self.call("POST", "/new/reveal", version)["token"], second)
        self.assertNotIn(second, self.tokens_path.read_text())
        Path(str(self.tokens_path) + ".key").unlink()
        self.call("POST", "/new/reveal", version, status=503)
        self.call("PATCH", "/new", dict(version, rotate=True), status=503)
        self.assertEqual(self.tokens_obj.lookup(second)["name"], "new")

    def test_hash_only_backfill_preserves_credential_and_checks_scope(self):
        self.login()
        row = self.row("bob")
        version = {"version": row["version"]}
        self.assertFalse(row["recoverable"])
        self.call("POST", "/bob/backfill", dict(version, token="wrong"), status=400)
        self.assertFalse(self.row("bob")["recoverable"])
        self.call("POST", "/bob/backfill", dict(version, token=self.user_token))
        self.assertEqual(self.row("bob")["version"], row["version"])
        self.assertEqual(self.tokens_obj.lookup(self.user_token)["name"], "bob")
        self.assertNotIn(self.user_token, self.tokens_path.read_text())
        self.assertEqual(self.call("POST", "/bob/reveal", version)["token"], self.user_token)
        self.login("limited", code=False)
        self.call("POST", "/bob/reveal", version, status=403)
        self.call("POST", "/bob/backfill", dict(version, token=self.user_token), status=403)

    def test_external_digest_can_be_backfilled_without_modifying_source(self):
        self.login()
        token = "legacy-test-credential"
        entry = {"name": "external", "sha256": fixture.http.sha256(token)}
        path = Path(self.tmp.name) / "legacy.json"
        raw = json.dumps([entry])
        path.write_text(raw)
        with patch.object(self.tokens_obj, "legacy", str(path)):
            version = {"version": self.row("external")["version"]}
            self.call("POST", "/external/backfill", dict(version, token=token))
            self.assertEqual(self.call("POST", "/external/reveal", version)["token"], token)
            self.assertTrue(self.row("external")["recoverable"])
            self.assertEqual(path.read_text(), raw)
            self.assertEqual(self.tokens_obj.lookup(token)["name"], "external")
