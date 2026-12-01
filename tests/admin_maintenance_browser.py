"""Run directly with Playwright and Chrome. Only uses a temporary token file and cache."""
import os
from unittest.mock import patch

from playwright.sync_api import expect, sync_playwright
import test_admin_batch1 as fixture


with sync_playwright() as playwright:
    case = fixture.AdminBatch1Tests()
    case.setUp()
    browser = None
    try:
        browser = playwright.chromium.launch(channel="chrome", headless=True)
        page = browser.new_page()
        errors = []
        page.on("pageerror", lambda e: errors.append(str(e)))
        with patch.object(fixture.admin_overview.core, "op_ping", return_value="ok"):
            page.goto("http://127.0.0.1:%d/admin" % case.port)
            page.locator("#token-input").fill(case.admin_token)
            page.locator("#login-btn").click()
            page.locator('[data-page="members"]').click()
            page.get_by_placeholder("成员名").fill("browser-member")
            page.get_by_text("新增成员", exact=True).last.click()
            expect(page.get_by_text("成员凭据已更新")).to_be_visible()
            issued = page.locator("textarea").first.input_value()
            assert case.tokens_obj.lookup(issued)["name"] == "browser-member"
            page.get_by_text("完成", exact=True).click()
            card = page.locator("section").filter(has=page.get_by_role("heading", name="browser-member"))
            # 先用另一请求修改服务器上的权限，当前标签仍持有旧表单。
            _, _, members = case.req("GET","/api/admin/tokens",case.admin_token)
            version = next(r["version"] for r in members["items"] if r["name"]=="browser-member")
            status, _, _ = case.req("PATCH","/api/admin/tokens/browser-member",case.admin_token,
                                    {"Origin":"http://127.0.0.1:%d" % case.port},{"code":False,"version":version})
            assert status == 200
            card.get_by_text("保存权限",exact=True).click()
            page.get_by_text("刷新成员列表",exact=True).click()
            expect(card.get_by_label("查看源码")).not_to_be_checked()
            assert not case.tokens_obj.lookup(issued)["code"]
            page.once("dialog", lambda dialog: dialog.dismiss())
            card.get_by_text("删除", exact=True).click()
            assert case.tokens_obj.lookup(issued)
            page.once("dialog", lambda dialog: dialog.accept())
            card.get_by_text("删除", exact=True).click()
            expect(card).to_have_count(0)
            assert case.tokens_obj.lookup(issued) is None

            old = case.cache / "worktrees" / "browser.stale-1"
            old.mkdir(parents=True)
            os.utime(old,(1,1))
            page.locator('[data-page="gc"]').click()
            page.get_by_text("预览候选",exact=True).click()
            expect(page.get_by_text("执行确认的清理")).to_be_visible()
            page.once("dialog", lambda dialog: dialog.accept())
            page.get_by_text("执行确认的清理").click()
            expect(page.get_by_text("gc · 成功 · martin")).to_be_visible()
            task = page.locator("main h1").inner_text().split()[-1]
            assert not old.exists()
            page.reload()
            page.locator('[data-page="tasks"]').click()
            page.get_by_text("gc · 成功 · martin · "+task).click()
            expect(page.get_by_role("heading",name="任务 "+task)).to_be_visible()
            page.locator('[data-page="audit"]').click()
            page.get_by_text(task,exact=True).first.click()
            expect(page.get_by_text("gc · 成功 · martin")).to_be_visible()
            single = case.cache / "worktrees" / "single.stale-1"
            single.mkdir()
            page.locator('[data-page="storage"]').click()
            page.get_by_text("刷新快照",exact=True).click()
            entry = page.locator("tr").filter(has_text=single.name)
            expect(entry).to_be_visible()
            page.once("dialog", lambda dialog: dialog.dismiss())
            entry.get_by_role("button",name="删除").click()
            assert single.exists()
            page.once("dialog", lambda dialog: dialog.accept())
            entry.get_by_role("button",name="删除").click()
            expect(entry).to_have_count(0)
            assert not single.exists()

            page.locator('[data-page="tasks"]').click()
            page.get_by_text("全部任务",exact=True).click()
            page.get_by_label("检查 ELK 连通性与服务映射").uncheck()
            expect(page.get_by_label("包含生产环境")).to_be_disabled()
            page.get_by_label("诊断日志窗口").select_option("1")
            with patch.object(fixture.diag,"run_doctor",return_value={"rows":[
                    {"level":"SEC","message":"测试分组"},{"level":"WARN","message":"示例警告","action":"检查配置"}]}) as doctor:
                page.get_by_text("运行诊断",exact=True).click()
                expect(page.get_by_role("heading",name="诊断报告")).to_be_visible()
                expect(page.get_by_text("WARN 1",exact=True)).to_be_visible()
                expect(page.get_by_text("检查配置",exact=True)).to_be_visible()
                doctor.assert_called_once_with(days=1,connectivity=False,confirm_production=False,fix=False,structured=True)
            page.locator('[data-page="audit"]').click()
            page.get_by_placeholder("动作，例如 token.rotate").fill("storage.delete")
            page.get_by_text("筛选",exact=True).click()
            expect(page.get_by_role("cell",name="storage.delete",exact=True)).to_be_visible()
            assert not errors, errors
    finally:
        if browser is not None:
            browser.close()
        case.tearDown()
