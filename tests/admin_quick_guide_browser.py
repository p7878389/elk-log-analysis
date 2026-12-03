"""Run directly with Python Playwright and Chrome against the bundled admin UI."""
import os
from pathlib import Path
import unittest
from unittest.mock import patch

from playwright.sync_api import expect, sync_playwright
import test_admin_batch1 as fixture
import admin_users


class QuickGuideBrowserTests(unittest.TestCase):
    def setUp(self):
        server = fixture.AdminBatch1Tests()
        server.setUp()
        self.addCleanup(server.tearDown)
        self.server = server
        users = Path(server.tmp.name) / "admin_users.json"
        env = patch.dict(os.environ, {"ELK_ADMIN_USERS_FILE": str(users)})
        env.start()
        self.addCleanup(env.stop)
        admin_users.set_user_password(
            "owner", password="BrowserPassword123", http_mod=fixture.http
        )

        playwright = sync_playwright().start()
        self.addCleanup(playwright.stop)
        browser = playwright.chromium.launch(channel="chrome")
        self.addCleanup(browser.close)
        self.page = browser.new_page()
        self.page.context.grant_permissions(["clipboard-read", "clipboard-write"])
        self.page.goto(f"http://127.0.0.1:{server.port}/admin")
        self.page.evaluate("""() => {
            window.__cspViolations = [];
            document.addEventListener('securitypolicyviolation', (e) => {
                window.__cspViolations.push(e.violatedDirective || e.effectiveDirective || 'csp');
            });
        }""")
        self.page.locator("#username-input").fill("owner")
        self.page.locator("#password-input").fill("BrowserPassword123")
        self.page.locator("#login-btn").click()
        expect(self.page.locator("#user-menu-btn")).to_contain_text("owner")

    def test_quick_guide_drawer_actions_and_navigation(self):
        trigger = self.page.locator("#quick-guide-trigger")
        expect(trigger).to_be_visible()
        trigger.click()

        drawer = self.page.locator("#drawer-backdrop.open .drawer")
        expect(drawer).to_be_visible()
        expect(drawer).to_contain_text("控制台使用指南")
        expect(drawer).to_contain_text(f"http://127.0.0.1:{self.server.port}/mcp")
        expect(drawer).to_contain_text("owner")

        # Copy MCP endpoint URL
        drawer.locator("button", has_text="复制").first.click()
        expect(self.page.locator(".toast")).to_contain_text("已复制MCP 接入地址")
        self.assertEqual(
            self.page.evaluate("navigator.clipboard.readText()"),
            f"http://127.0.0.1:{self.server.port}/mcp",
        )

        # Quick jump to Members closes drawer and navigates
        drawer.get_by_role("button", name="前往成员管理").click()
        expect(self.page.locator("#drawer-backdrop.open")).to_have_count(0)
        expect(self.page.get_by_role("heading", name="成员与 Token 列表")).to_be_visible()

        # Reopen and quick jump to Workbench
        trigger.click()
        expect(drawer).to_be_visible()
        drawer.get_by_role("button", name="打开排障工作台").click()
        expect(self.page.locator("#drawer-backdrop.open")).to_have_count(0)
        expect(self.page.locator(".topbar-title")).to_have_text("排障工作台")
        self.assertIn("#workbench", self.page.url)

        # Reopen and close via Escape
        trigger.click()
        expect(drawer).to_be_visible()
        self.page.keyboard.press("Escape")
        expect(self.page.locator("#drawer-backdrop.open")).to_have_count(0)

        # Zero CSP violations across all interactions
        self.assertEqual(self.page.evaluate("() => window.__cspViolations"), [])


if __name__ == "__main__":
    unittest.main()
