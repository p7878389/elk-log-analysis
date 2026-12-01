import { appState, loadView, navigate, pollAfter, registerReset, stopPolling } from "./console.js";
import { el, fmtBytes } from "./dom.js";

const INDEX_LOG_RE = /^index\/(?:runs\/[0-9a-f]{32}|[A-Za-z0-9_.@+-]+)\.log$/;

let view = null;
registerReset(() => { view = null; });

function fileLabel(f) {
  if (!f.exists) return f.name + " (未生成)";
  return f.size == null ? f.name : (f.name + " (" + fmtBytes(f.size) + ")");
}

export async function loadOpLogs() {
  view = null;
  return loadView("/api/admin/logs/files", "加载运维日志列表失败：", (response) => {
    appState.logFiles = (response.files || []).map((f) => Object.assign({}, f));
    if (INDEX_LOG_RE.test(appState.selectedLog) && !appState.logFiles.some((f) => f.name === appState.selectedLog)) {
      appState.logFiles.push({ name: appState.selectedLog, exists: false, size: null });
    }
    if (!appState.logFiles.some((f) => f.name === appState.selectedLog) && appState.logFiles.length) {
      appState.selectedLog = appState.logFiles[0].name;
    }
    renderOpLogsShell();
    return fetchSelectedOpLog();
  });
}

function updateFileButtons() {
  if (!view) return;
  for (const [name, btn] of view.fileButtons.entries()) {
    const info = appState.logFiles.find((f) => f.name === name);
    btn.className = "btn mono" + (name === appState.selectedLog ? " btn-active" : "");
    if (info) btn.textContent = fileLabel(info);
  }
}

async function fetchSelectedOpLog() {
  const params = new URLSearchParams({ name: appState.selectedLog, lines: String(appState.logLines) });
  if (appState.logGrep) params.set("grep", appState.logGrep);
  return loadView("/api/admin/logs/file?" + params.toString(), "读取日志失败：", (response) => {
    appState.logData = response;
    const entry = appState.logFiles.find((f) => f.name === appState.selectedLog);
    if (entry && response) {
      entry.exists = Boolean(response.exists);
      if (response.exists && response.size != null) entry.size = response.size;
    }
    renderOpLogContent();
    if (appState.logAutoRefresh && appState.page === "logs") {
      pollAfter(3000, fetchSelectedOpLog);
    }
  }, null, null, (error) => {
    appState.logAutoRefresh = false;
    stopPolling();
    if (!view || !document.getElementById("main").contains(view.root)) {
      document.getElementById("main").replaceChildren(
        el("div", { className: "card alert alert-error", text: "读取日志失败：" + error.message })
      );
      return;
    }
    if (view.autoCheck) view.autoCheck.checked = false;
    view.errBox.textContent = "读取日志失败：" + error.message + "（已暂停自动刷新）";
    view.errBox.classList.remove("hidden");
  });
}

export function openOpLog(name) {
  appState.selectedLog = name;
  navigate("logs");
}

function renderOpLogsShell() {
  const main = document.getElementById("main");
  const fileButtons = new Map();
  const fileButtonList = (appState.logFiles || []).map((f) => {
    const btn = el("button", {
      className: "btn mono" + (f.name === appState.selectedLog ? " btn-active" : ""),
      text: fileLabel(f),
      onClick: () => {
        appState.selectedLog = f.name;
        updateFileButtons();
        fetchSelectedOpLog();
      },
    });
    fileButtons.set(f.name, btn);
    return btn;
  });

  const grepInput = el("input", { value: appState.logGrep, placeholder: "关键词过滤 (grep)" });
  const linesSelect = el("select", {
    onChange: (ev) => { appState.logLines = Number(ev.target.value); fetchSelectedOpLog(); },
  },
    el("option", { value: "200", text: "最后 200 行", selected: appState.logLines === 200 }),
    el("option", { value: "500", text: "最后 500 行", selected: appState.logLines === 500 }),
    el("option", { value: "2000", text: "最后 2000 行", selected: appState.logLines === 2000 })
  );

  const autoCheck = el("input", {
    type: "checkbox",
    checked: appState.logAutoRefresh,
    onChange: (ev) => {
      appState.logAutoRefresh = ev.target.checked;
      stopPolling();
      if (appState.logAutoRefresh) {
        pollAfter(3000, fetchSelectedOpLog);
      }
    },
  });

  const toolbar = el("form", {
    className: "flex",
    onSubmit: (ev) => { ev.preventDefault(); appState.logGrep = grepInput.value.trim(); fetchSelectedOpLog(); },
  },
    grepInput,
    linesSelect,
    el("button", { type: "submit", className: "btn btn-primary", text: "过滤/刷新" }),
    el("label", { className: "flex small muted" }, autoCheck, "每 3 秒自动刷新")
  );

  const errBox = el("div", { className: "alert alert-error hidden" });
  const metaEl = el("div", { className: "muted small mono", text: "正在加载日志..." });
  const bodyWrap = el("div");
  const card = el("div", { className: "card stack" },
    el("div", { className: "flex" }, fileButtonList),
    toolbar,
    errBox,
    metaEl,
    bodyWrap
  );

  main.replaceChildren(
    el("div", { className: "row" },
      el("div", null,
        el("h1", { text: "服务端运维日志查看器" }),
        el("div", { className: "muted small", text: "严格白名单读取 sync.log / gc.log / gitnexus-mcp.log / index/*.log，自动脱敏" })
      )
    ),
    card
  );

  view = { root: card, fileButtons, autoCheck, errBox, metaEl, bodyWrap };
}

function renderOpLogContent() {
  if (!view || !document.getElementById("main").contains(view.root)) {
    renderOpLogsShell();
  }
  updateFileButtons();
  view.errBox.textContent = "";
  view.errBox.classList.add("hidden");
  const data = appState.logData || {};
  const lines = data.lines || [];
  view.metaEl.textContent = data.exists
    ? ("文件: " + data.file + " · 大小: " + fmtBytes(data.size) + " · 更新: " + (data.mtime || "-") + (data.total_matched == null ? " · 显示末尾 " + lines.length : " · 匹配 " + data.total_matched) + " 行" + (data.truncated ? "（已截断仅显示末尾）" : ""))
    : ("文件 " + (data.file || appState.selectedLog) + " 尚未生成。");

  if (data.exists && lines.length) {
    const existingPre = view.bodyWrap.firstElementChild;
    const text = lines.join("\n");
    if (existingPre && existingPre.tagName === "PRE") {
      if (existingPre.textContent !== text) existingPre.textContent = text;
    } else {
      view.bodyWrap.replaceChildren(el("pre", { className: "code-block", text }));
    }
  } else {
    view.bodyWrap.replaceChildren(
      el("div", { className: "muted small", text: data.error ? ("读取失败: " + data.error) : "暂无日志内容。" })
    );
  }
}
