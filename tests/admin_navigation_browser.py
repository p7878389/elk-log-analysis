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
            pending.splice(i, 1)[0].resolve({ok: status === 200, status, json: async () => data});
            await new Promise(resolve => setTimeout(resolve, 0));
          };
          const nav = page => document.querySelector('[data-page="' + page + '"]').click();
          const main = document.getElementById('main');
          const check = (ok, message) => { if (!ok) throw Error(message); };
          document.querySelector('#token-input').value = 'demo';
          document.querySelector('#login-btn').click();
          await finish('/me', {user:{name:'demo',admin:true}});
          nav('audit');
          await finish('/audit?', {items:[],coverage:{label:'新页面'}});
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
          await finish('/logs/files', {files:[{name:'sync.log'}]});
          await finish('/logs/file?', {file:'sync.log',exists:true,lines:['日志样例']});
          check(main.textContent.includes('日志样例'), '日志模块未渲染');
          main.querySelector('[type=checkbox]').click();
          await new Promise(resolve => setTimeout(resolve, 3100));
          check(pending.length === 1 && pending[0].url.includes('/logs/file?'), '总览轮询未清理或日志未刷新');
          nav('audit');
          await finish('/audit?', {items:[],coverage:{label:'新页面'}});
          await finish('/logs/file?', {}, 401);
          await new Promise(resolve => setTimeout(resolve, 3100));
          check(!pending.length && main.textContent.includes('新页面'), '离开页面后仍在轮询');
          check(!document.querySelector('#app-shell').classList.contains('hidden'), '过期请求导致退出');
          document.querySelector('#logout-btn').click();
          check(document.querySelector('#app-shell').classList.contains('hidden'), '退出失败');
        }""")
        assert not errors, errors
    finally:
        browser.close()
        server.shutdown()
