import { el, pill } from "./dom.js";

export const TOKEN_KEY = "elk_admin_bearer_token";

function defaultCallsFilter() {
  return {
    days: 7,
    hours: null,
    user: "",
    tool: "",
    env: "",
    cat: "",
    ok: "",
    event_id: "",
    page: 1,
    page_size: 50,
    from_overview: false,
  };
}

function defaultAuditFilter() {
  return { days: 30, actor: "", action: "", page: 1 };
}

export const appState = {
  token: "",
  me: null,
  page: "overview",
  overview: null,
  investigation: null,
  callsFilter: defaultCallsFilter(),
  callsSavedFilter: null,
  callsData: null,
  auditFilter: defaultAuditFilter(),
  auditData: null,
  logFiles: [],
  selectedLog: "sync.log",
  logLines: 200,
  logGrep: "",
  logAutoRefresh: false,
  logData: null,
};

let viewRequest = 0;
const resetHooks = [];

export function registerReset(fn) {
  resetHooks.push(fn);
}

function extractErrorMessage(data, status) {
  const raw = data && data.error;
  if (typeof raw === "string" && raw) return raw;
  if (raw && typeof raw.message === "string" && raw.message) return raw.message;
  return "HTTP " + status;
}

async function apiFetch(path, options, requestId) {
  const opts = Object.assign({ method: "GET", headers: {} }, options || {});
  opts.headers = Object.assign({}, opts.headers, { Authorization: "Bearer " + appState.token });
  const resp = await fetch(path, opts);
  let data = null;
  try {
    data = await resp.json();
  } catch {
    data = { error: "服务端返回非 JSON 响应（HTTP " + resp.status + "）" };
  }
  if (!resp.ok) {
    const err = new Error(extractErrorMessage(data, resp.status));
    err.status = resp.status;
    err.data = data;
    if (resp.status === 401 && (requestId === undefined || requestId === viewRequest)) {
      logout("会话已失效或 Token 无效，请重新登录");
    }
    throw err;
  }
  return data;
}

export function showLogin(errMsg) {
  stopPolling();
  document.getElementById("app-shell").classList.add("hidden");
  document.getElementById("login-view").classList.remove("hidden");
  const errBox = document.getElementById("login-error");
  if (errMsg) {
    errBox.textContent = errMsg;
    errBox.classList.remove("hidden");
  } else {
    errBox.classList.add("hidden");
  }
}

export function logout(reason) {
  ++viewRequest;
  stopPolling();
  appState.token = "";
  appState.me = null;
  appState.page = "overview";
  appState.overview = null;
  appState.investigation = null;
  appState.callsFilter = defaultCallsFilter();
  appState.callsSavedFilter = null;
  appState.callsData = null;
  appState.auditFilter = defaultAuditFilter();
  appState.auditData = null;
  appState.logFiles = [];
  appState.selectedLog = "sync.log";
  appState.logLines = 200;
  appState.logGrep = "";
  appState.logAutoRefresh = false;
  appState.logData = null;
  sessionStorage.removeItem(TOKEN_KEY);
  const tokenInput = document.getElementById("token-input");
  if (tokenInput) tokenInput.value = "";
  const callsBadge = document.getElementById("nav-calls-badge");
  if (callsBadge) callsBadge.textContent = "";
  const topUser = document.getElementById("top-user");
  if (topUser) topUser.textContent = "";
  const topPerms = document.getElementById("top-perms");
  if (topPerms) topPerms.replaceChildren();
  for (const fn of resetHooks) fn();
  document.getElementById("main").replaceChildren();
  showLogin(reason || "");
}

let timer;
let loaders;

export function registerPages(pages) {
  loaders = pages;
}

export function stopPolling() {
  clearTimeout(timer);
}

export function pollAfter(delay, callback) {
  stopPolling();
  const scheduledFor = viewRequest;
  timer = setTimeout(() => {
    if (scheduledFor === viewRequest) callback();
  }, delay);
}

export async function loadView(path, failureMessage, onSuccess, onSettled, options, onError) {
  stopPolling();
  const requestId = ++viewRequest;
  try {
    const data = await apiFetch(path, options, requestId);
    if (requestId === viewRequest) await onSuccess(data);
  } catch (error) {
    if (requestId === viewRequest && error.status !== 401) {
      if (onError) {
        onError(error);
      } else {
        const message = el("div", { className: "card alert alert-error", text: failureMessage + error.message });
        if (error.status === 409 && appState.page === "members") {
          message.append(el("button", { className: "btn", text: "刷新成员列表", onClick: () => navigate("members") }));
        }
        document.getElementById("main").replaceChildren(message);
      }
    }
  } finally {
    if (requestId === viewRequest && onSettled) onSettled();
  }
}

export async function refreshMe() {
  try {
    const me = await apiFetch("/api/admin/me");
    appState.me = me;
    renderShellHeader();
    return me;
  } catch (error) {
    if (error.status === 403) {
      logout(error.message || "管理员权限已撤销，请重新登录");
    }
    return null;
  }
}

export async function verifyAndEnter(token) {
  const btn = document.getElementById("login-btn");
  const errBox = document.getElementById("login-error");
  errBox.classList.add("hidden");
  btn.disabled = true;
  btn.textContent = "验证中...";
  try {
    appState.token = token.trim();
    const me = await apiFetch("/api/admin/me");
    appState.me = me;
    sessionStorage.setItem(TOKEN_KEY, appState.token);
    const tokenInput = document.getElementById("token-input");
    if (tokenInput) tokenInput.value = "";
    renderShellHeader();
    document.getElementById("login-view").classList.add("hidden");
    document.getElementById("app-shell").classList.remove("hidden");
    navigate("overview");
  } catch (e) {
    appState.token = "";
    sessionStorage.removeItem(TOKEN_KEY);
    errBox.textContent = e.message || "登录失败";
    errBox.classList.remove("hidden");
  } finally {
    btn.disabled = false;
    btn.textContent = "验证并进入控制台";
  }
}

function renderShellHeader() {
  const me = appState.me;
  if (!me) return;
  document.getElementById("top-version").textContent = "v" + (me.server_version || "1.0.0");
  document.getElementById("top-user").textContent = "管理员: " + me.user.name;
  const perms = document.getElementById("top-perms");
  perms.replaceChildren();
  if (me.user.admin) perms.append(pill("admin", "primary"));
  if (me.user.prod) perms.append(pill("prod", "error"));
  if (me.user.code) perms.append(pill("code", "success"));

  const banner = document.getElementById("origin-banner");
  const allowedOrigins = Array.isArray(me.write_origins) ? me.write_origins : [];
  const originMismatch = Boolean(me.write_enabled && allowedOrigins.length && !allowedOrigins.includes(window.location.origin));
  if (!me.write_enabled && me.write_hint) {
    banner.textContent = "只读模式提示：" + me.write_hint;
    banner.classList.remove("hidden");
  } else if (originMismatch) {
    banner.textContent = "只读模式提示：当前访问 Origin（" + window.location.origin + "）不在允许的写操作 Origin（" + allowedOrigins.join(", ") + "）中，管理写接口将返回 403。";
    banner.classList.remove("hidden");
  } else {
    banner.classList.add("hidden");
  }
}

/* ---------------- 导航 ---------------- */

export function navigate(page) {
  ++viewRequest;
  stopPolling();
  appState.page = page;
  document.querySelectorAll(".nav-btn").forEach((b) => {
    b.classList.toggle("active", b.dataset.page === page);
  });
  loaders[page]();
}

export function writeView(path, method, data, onSuccess, hooks) {
  const { onError, onSettled } = hooks || {};
  return loadView("/api/admin/" + path, "操作失败：", onSuccess, onSettled || null, {
    method, headers: { "Content-Type": "application/json" }, body: JSON.stringify(data)
  }, onError || null);
}
