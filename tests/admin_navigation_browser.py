"""Run with Python Playwright and Chrome installed. Serve modules with the real admin handler."""
from pathlib import Path
import sys
import threading
from unittest.mock import patch

from playwright.sync_api import sync_playwright

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import mcp_http as http

with patch.object(http, "ADMIN_UI", True), http.HTTPServer(("127.0.0.1", 0), http.Handler) as server, sync_playwright() as playwright:
    threading.Thread(target=server.serve_forever, daemon=True).start()
    browser = playwright.chromium.launch(channel="chrome", headless=True)
    try:
        page = browser.new_page()
        errors = []
        page.on("pageerror", lambda error: errors.append(str(error)))
        page.goto("http://127.0.0.1:%d/admin" % server.server_port)
        page.evaluate("""async () => {
          const pending = [];
          window.fetch = (url) => new Promise(resolve => pending.push({url, resolve}));
          const finish = async (suffix, data, status = 200) => {
            const i = pending.findIndex(r => r.url.includes(suffix));
            if (i < 0) throw Error('缺少请求 ' + suffix);
            pending.splice(i, 1)[0].resolve({ok: status >= 200 && status < 300, status, json: async () => data});
            await new Promise(resolve => setTimeout(resolve, 0));
          };
          const nav = page => document.querySelector('[data-page="' + page + '"]').click();
          const main = document.getElementById('main');
          const check = (ok, message) => { if (!ok) throw Error(message); };
          document.querySelector('#token-input').value = 'demo';
          document.querySelector('#login-btn').click();
          await finish('/me', {user:{name:'demo',admin:true,code:true,prod:false}});
          check(document.querySelector('#token-input').value === '', '登录成功后未清空 token 输入框');
          nav('audit');
          await finish('/audit?', {items:[],total:0,page:1,page_size:50,coverage:{label:'新页面'}});
          const expected = main.textContent;
          await finish('/overview', {snapshots:{}});
          check(expected.includes('新页面') && main.textContent === expected, '旧总览覆盖当前页面');

          nav('calls');
          const calls = label => ({items:[],summary:{total:1},coverage:{label}});
          await finish('/calls?', calls('初始'));
          const clickRange = text => [...main.querySelectorAll('button')].find(b => b.textContent === text).click();
          clickRange('近 30 天');
          clickRange('近 24 小时');
          await finish('hours=24', calls('新筛选'));
          await finish('days=30', calls('旧筛选'));
          check(main.textContent.includes('新筛选') && !main.textContent.includes('旧筛选'), '旧筛选覆盖新筛选');

          nav('overview');
          await finish('/overview', {snapshots:{storage:{refreshing:true}}});
          check(main.querySelector('h1').textContent.includes('总览'), '总览未渲染');
          nav('logs');
          await finish('/logs/files', {files:[{name:'sync.log',exists:true,size:12}]});
          await finish('/logs/file?', {file:'sync.log',exists:true,size:12,lines:['日志样例']});
          check(main.textContent.includes('日志样例'), '日志模块未渲染');
          const grepInput = main.querySelector('input[placeholder*="grep"]');
          grepInput.value = 'unsaved-grep';
          grepInput.focus();
          main.querySelector('[type=checkbox]').click();
          await new Promise(resolve => setTimeout(resolve, 3100));
          check(pending.length === 1 && pending[0].url.includes('/logs/file?'), '总览轮询未清理或日志未刷新');
          await finish('/logs/file?', {file:'sync.log',exists:true,size:24,lines:['日志刷新后']});
          check(main.textContent.includes('日志刷新后'), '日志内容未增量更新');
          check(grepInput.value === 'unsaved-grep' && document.activeElement === grepInput, '自动刷新打断 grep 输入或焦点');
          await new Promise(resolve => setTimeout(resolve, 3100));
          check(pending.length === 1 && pending[0].url.includes('/logs/file?'), '第二次日志轮询未触发');
          await finish('/logs/file?', {error:'磁盘错误'}, 500);
          check(!main.querySelector('[type=checkbox]').checked, '日志报错后未取消自动刷新勾选');
          await new Promise(resolve => setTimeout(resolve, 3100));
          check(!pending.length, '日志报错后未停止轮询');

          nav('logs');
          await finish('/logs/files', {files:[{name:'sync.log',exists:true,size:12}]});
          await finish('/logs/file?', {file:'sync.log',exists:true,lines:['日志样例']});
          main.querySelector('[type=checkbox]').click();
          await new Promise(resolve => setTimeout(resolve, 3100));
          nav('audit');
          const auditItem = {ts:'2026-01-01T00:00:00',actor:'demo',action:'gc',target:'wt',ok:true,task_id:'gone-404'};
          await finish('/audit?', {items:[auditItem],total:100,page:1,page_size:50,coverage:{label:'新页面'}});
          await finish('/logs/file?', {}, 401);
          await new Promise(resolve => setTimeout(resolve, 3100));
          check(!pending.length && main.textContent.includes('新页面'), '离开页面后仍在轮询');
          check(!document.querySelector('#app-shell').classList.contains('hidden'), '过期请求导致退出');

          // 审计分页缩小后「上一页」保持可点，且历史 404 task_id 可恢复任务列表
          [...main.querySelectorAll('button')].find(b => b.textContent === '下一页').click();
          await finish('page=2', {items:[],total:10,page:2,page_size:50,coverage:{label:'总页数缩小'}});
          const prevBtn = [...main.querySelectorAll('button')].find(b => b.textContent === '上一页');
          check(prevBtn && !prevBtn.disabled, '总页数缩小时上一页被误禁用');
          prevBtn.click();
          await finish('page=1', {items:[auditItem],total:10,page:1,page_size:50,coverage:{label:'回到首页'}});
          [...main.querySelectorAll('button')].find(b => b.textContent === 'gone-404').click();
          await finish('/tasks/gone-404', {error:'任务不存在'}, 404);
          const backAll = [...main.querySelectorAll('button')].find(b => b.textContent === '全部任务');
          check(Boolean(backAll), '历史 404 任务缺少全部任务恢复按钮');
          backAll.click();
          await finish('/api/admin/tasks', {items:[{id:'t-ok',kind:'gc',status:'success',actor:'demo',target:{}}]});
          check(main.querySelector('h1').textContent.includes('后台任务与诊断'), '点击全部任务后未恢复任务列表');
          [...main.querySelectorAll('button')].find(b => b.textContent.includes('t-ok')).click();
          await finish('/tasks/t-ok', {id:'t-ok',kind:'gc',status:'success',actor:'demo',target:{},result:{}});
          [...main.querySelectorAll('button')].find(b => b.textContent === '查看任务审计').click();
          await finish('task_id=t-ok', {items:[auditItem],total:100,page:1,page_size:50,coverage:{label:'任务审计'}});
          [...main.querySelectorAll('button')].find(b => b.textContent === '下一页').click();
          await finish('page=2', {items:[],total:100,page:2,page_size:50,coverage:{label:'任务审计第2页'}});
          [...main.querySelectorAll('button')].find(b => b.textContent === '解除任务筛选').click();
          await finish('/audit?days=30&page=1', {items:[auditItem],total:10,page:1,page_size:50,coverage:{label:'已解除筛选'}});
          check(main.textContent.includes('第 1 / 1 页'), '解除任务筛选未重置为第 1 页');

          // 工作台切换环境保留已填输入，413 JSON-RPC 对象型 error 保留表单且不出现 [object Object]
          nav('workbench');
          const catalog = {default:'test',environments:[{name:'test',production:false},{name:'dev',production:false}]};
          await finish('/api/admin/tool', catalog);
          const findQueryInput = () => [...main.querySelectorAll('label')].find(l => l.textContent.trim() === '查询')?.querySelector('input');
          const queryInput = findQueryInput();
          check(Boolean(queryInput), '工作台缺少查询输入框');
          queryInput.value = 'order-keep-me';
          const envSel = main.querySelector('select[aria-label="环境"]');
          envSel.value = 'dev';
          envSel.dispatchEvent(new Event('change'));
          const queryAfter = findQueryInput();
          check(queryAfter && queryAfter.value === 'order-keep-me', '切换环境清空了已填查询条件');
          main.querySelector('button[type="submit"]').click();
          await finish('/api/admin/tool', {jsonrpc:'2.0',id:null,error:{code:-32000,message:'请求体过大'}}, 413);
          check(main.textContent.includes('请求体过大') && !main.textContent.includes('[object Object]'), '对象型 JSON-RPC 错误渲染异常');
          const queryStill = findQueryInput();
          check(queryStill && queryStill.value === 'order-keep-me', '工作台报错后销毁了表单');

          document.querySelector('#logout-btn').click();
          check(document.querySelector('#app-shell').classList.contains('hidden'), '退出失败');
          check(document.querySelector('#token-input').value === '', '退出后 token 输入框仍有残留');
        }""")
        assert not errors, errors
    finally:
        browser.close()
        server.shutdown()
