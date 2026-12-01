"""Chrome integration: real HTTP, local Git commits, isolated GitNexus home and a deterministic ELK response."""
from datetime import datetime, timedelta, timezone
import json
import sys
import os
import shutil
from unittest.mock import patch

from playwright.sync_api import expect, sync_playwright
import test_admin_batch3 as batch3

case = batch3.WorkbenchTests()
case.setUp()
try:
    sha = case.sample_repo()
    core = batch3.fixture.admin_overview.core
    env = core.get_env(core.load_config(),"test")
    env["mask"] = True
    hit = {"_source":{"host":{"name":"orders"},"traceId":"trace-ui-018","level":"ERROR","message":"订单 13812345678",
                      "stack_trace":"java.lang.Exception: sample\n at sample.App.run(App.java:2)"}}
    result = {"env":env,"index":"test-logs","total":1,"took":3,"notes":[],"hits":[hit]}
    diag = batch3.fixture.diag
    diag.log_call("elk_trace",{"env":"test","trace_id":"trace-ui-018"},False,5,err="timeout",user="martin")
    stamp = (datetime.now()-timedelta(days=10)).replace(microsecond=0)
    legacy = {"ts":stamp.isoformat(),"tool":"elk_trace","env":"test","ok":False,"ms":1,
              "args":["trace_id"],"id":"old-event","user":"martin","err":"historical fixture","ref_trace_id":"trace-old"}
    with open(diag.log_path(),"a") as f:
        f.write(json.dumps(legacy)+"\n")
    binary = shutil.which("gitnexus")
    if not binary:
        raise RuntimeError("浏览器端到端索引验证需要本地 gitnexus")
    with patch.dict(os.environ,{"GITNEXUS_HOME":str(case.cache / "gn-home"),"ELK_CODE_GITNEXUS":binary}), \
         patch.object(batch3.fixture.admin_overview.core,"search_result",return_value=result) as search, \
         patch.object(batch3.fixture.admin_overview.core,"op_ping",return_value="ok"), \
         patch.object(batch3.fixture.admin_overview.core,"follow_related",return_value=[]), sync_playwright() as playwright:
        browser = playwright.chromium.launch(channel="chrome",headless=True)
        try:
            page = browser.new_page()
            errors = []
            page.on("pageerror",lambda e:errors.append(str(e)))
            page.goto("http://127.0.0.1:%d/admin" % case.port)
            page.locator("#token-input").fill(case.admin_token)
            page.locator("#login-btn").click()
            page.get_by_text("查看调用 →",exact=True).first.click()
            event = page.get_by_text("已定位事件:",exact=False).inner_text()
            page.get_by_text("追踪业务日志",exact=True).click()
            expect(page.get_by_label("Trace ID")).to_have_value("trace-ui-018")
            page.get_by_role("button",name="执行",exact=True).click()
            expect(page.get_by_text("订单 138****5678",exact=True)).to_be_visible()
            page.get_by_text("定位此行源码",exact=True).click()
            expect(page.get_by_label("异常堆栈")).to_have_value(hit["_source"]["stack_trace"])
            page.get_by_role("button",name="执行",exact=True).click()
            expect(page.get_by_text("class App",exact=False).last).to_be_visible()
            page.get_by_text("为此提交准备索引",exact=True).click()
            expect(page.get_by_text("prepare · 成功 · martin",exact=True)).to_be_visible(timeout=60000)
            expect(page.get_by_text(sha,exact=False).last).to_be_visible()
            page.once("dialog",lambda dialog:dialog.accept())
            page.get_by_text("重建此索引",exact=True).click()
            expect(page.get_by_text("index · 成功 · martin",exact=True)).to_be_visible(timeout=60000)
            page.get_by_text("返回原调用列表",exact=True).click()
            expect(page.get_by_text(event,exact=True)).to_be_visible()
            page.get_by_text("近 30 天",exact=True).click()
            old = page.locator("tr").filter(has_text="historical fixture").first
            old.get_by_text("详情",exact=True).click()
            old.get_by_text("追踪业务日志",exact=True).click()
            expect(page.get_by_text("时间范围根据审计时间前后各 15 分钟估算，可修改。")).to_be_visible()
            page.get_by_role("button",name="执行",exact=True).click()
            expect(page.get_by_text("订单 138****5678",exact=True)).to_be_visible()
            sent = search.call_args.args[1]
            for k,minutes in (("since",-15),("until",15)):
                assert datetime.fromisoformat(sent[k].replace("Z","+00:00")) == stamp.astimezone(timezone.utc)+timedelta(minutes=minutes)
            page.locator('[data-page="tasks"]').click()
            with patch.object(batch3.code,"gitnexus_argv",return_value=[sys.executable,"-c","print('browser index failure');raise SystemExit(1)"]):
                page.once("dialog",lambda dialog: dialog.accept())
                page.get_by_text("重建此索引",exact=True).click()
                expect(page.get_by_text("index · 失败 · martin",exact=True)).to_be_visible(timeout=15000)
                page.get_by_text("查看索引日志",exact=True).click()
                expect(page.locator("pre").filter(has_text="browser index failure")).to_be_visible()
            with patch.dict(os.environ,{"ELK_GITLAB_URL":"https://git.test"}), \
                 patch.object(batch3.code,"clone_manual",return_value=("orders","fixture")) as clone:
                with patch.object(batch3.code,"resolve_commit",side_effect=RuntimeError("fixture prepare failure")):
                    _, item = case.post("repos/clone",{"env":"test","git_url":"https://git.test/g/orders.git",
                                                       "access_token":"test-secret","index":False})
                    assert case.wait_job(item["id"])["status"]=="failed"
                page.locator('[data-page="tasks"]').click()
                page.get_by_text("全部任务",exact=True).click()
                page.get_by_text("clone · 失败 · martin · "+item["id"],exact=True).click()
                page.get_by_text("继续准备工作树",exact=True).click()
                expect(page.get_by_label("仓库",exact=True)).to_have_value("orders")
                expect(page.get_by_label("临时 Token",exact=True)).to_have_count(0)
                page.get_by_role("button",name="执行",exact=True).click()
                expect(page.get_by_text("prepare · 成功 · martin",exact=True)).to_be_visible()
                clone.assert_called_once()
            assert not errors,errors
        finally:
            browser.close()
finally:
    case.doCleanups()
    case.tearDown()
