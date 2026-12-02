"""Run directly with Python Playwright and Chrome against the bundled admin UI."""
import os
from pathlib import Path
import unittest
from unittest.mock import patch

from playwright.sync_api import expect, sync_playwright
import test_admin_batch1 as fixture
import admin_users


class TokenRevealBrowserTests(unittest.TestCase):
    def setUp(self):
        server = fixture.AdminBatch1Tests()
        server.setUp()
        self.addCleanup(server.tearDown)
        users = Path(server.tmp.name) / "admin_users.json"
        env = patch.dict(os.environ, {"ELK_ADMIN_USERS_FILE": str(users)})
        env.start()
        self.addCleanup(env.stop)
        for name in ("owner", "other"):
            admin_users.set_user_password(name, password="BrowserPassword123", http_mod=fixture.http)

        playwright = sync_playwright().start()
        self.addCleanup(playwright.stop)
        browser = playwright.chromium.launch(channel="chrome")
        self.addCleanup(browser.close)
        self.page = browser.new_page()
        self.page.context.grant_permissions(["clipboard-read", "clipboard-write"])
        self.legacy_token = server.user_token
        self.page.goto(f"http://127.0.0.1:{server.port}/admin")
        self.login("owner")
        self.page.locator('[data-page="system"]').click()
        self.page.get_by_role("button", name="新增成员", exact=True).click()
        self.page.locator("#member-form-name").fill("browser-member")
        self.page.get_by_role("button", name="生成 Token 并保存").click()
        raw = self.page.locator(".token-bar code")
        expect(raw).to_be_visible()
        self.token = raw.inner_text()
        self.assertEqual(server.tokens_obj.lookup(self.token)["name"], "browser-member")

    def login(self, name):
        self.page.locator("#username-input").fill(name)
        self.page.locator("#password-input").fill("BrowserPassword123")
        self.page.locator("#login-btn").click()
        expect(self.page.locator("#user-menu-btn")).to_contain_text(name)

    def assert_members_without_token(self):
        expect(self.page.get_by_role("heading", name="成员与 Token 列表")).to_be_visible()
        expect(self.page.locator("body")).not_to_contain_text(self.token)
        expect(self.page.locator("#copy-raw-token-btn")).to_have_count(0)

    def open_saved_token(self):
        self.page.get_by_role("button", name="返回成员列表").click()
        self.page.get_by_role("row").filter(has_text="browser-member").click()
        expect(self.page.locator("body")).not_to_contain_text(self.token)
        self.page.get_by_role("button", name="查看明文").click(timeout=3000)
        expect(self.page.locator("#member-token-plain")).to_have_text(self.token)

    def test_backfill_existing_member(self):
        self.page.get_by_role("button", name="返回成员列表").click()
        row = self.page.get_by_role("row").filter(has_text="bob")
        row.click()
        original = self.page.get_by_label("补录当前 Token 原文")
        original.fill("incorrect-original")
        self.page.get_by_role("button", name="校验并保存").click()
        expect(self.page.get_by_role("alert")).to_contain_text("不匹配")
        original.fill(self.legacy_token)
        self.page.get_by_role("button", name="校验并保存").click()
        expect(self.page.get_by_role("button", name="查看明文")).to_be_visible()
        self.page.keyboard.press("Escape")
        row.click()
        self.page.get_by_role("button", name="查看明文").click()
        expect(self.page.locator("#member-token-plain")).to_have_text(self.legacy_token)

    def test_saved_token_copy_and_history(self):
        self.open_saved_token()
        self.page.get_by_role("button", name="复制完整 Token").click()
        self.assertEqual(self.page.evaluate("navigator.clipboard.readText()"), self.token)
        self.page.go_back()
        expect(self.page.locator("#member-token-plain")).to_have_count(0)
        self.page.go_forward()
        self.assert_members_without_token()
        self.page.get_by_role("row").filter(has_text="browser-member").click()
        expect(self.page.get_by_role("button", name="查看明文")).to_be_visible()
        expect(self.page.locator("body")).not_to_contain_text(self.token)

    def test_saved_token_switch_account(self):
        self.open_saved_token()
        self.page.keyboard.press("Escape")
        self.page.locator("#user-menu-btn").click()
        self.page.locator("#logout-btn").click()
        self.login("other")
        self.assert_members_without_token()
        self.page.get_by_role("row").filter(has_text="browser-member").click()
        expect(self.page.get_by_role("button", name="查看明文")).to_be_visible()
        expect(self.page.locator("body")).not_to_contain_text(self.token)

    def test_switch_account_in_same_tab(self):
        self.page.locator("#user-menu-btn").click()
        self.page.locator("#logout-btn").click()
        self.login("other")
        self.assert_members_without_token()

    def test_history_back_then_forward(self):
        self.page.go_back()
        expect(self.page.locator("#copy-raw-token-btn")).to_have_count(0)
        self.page.go_forward()
        self.assert_members_without_token()


if __name__ == "__main__":
    unittest.main()
