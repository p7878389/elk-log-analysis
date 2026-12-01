import { appState, loadView, navigate, pollAfter, stopPolling } from "./console.js";
import { el, fmtBytes } from "./dom.js";

export async function loadOpLogs() {
  return loadView("/api/admin/logs/files", "加载运维日志列表失败：", (response) => {
    appState.logFiles = response.files || [];
    if (/^index\/runs\/[0-9a-f]{32}\.log$/.test(appState.selectedLog)) {
      appState.logFiles.push({name:appState.selectedLog,exists:true});
    }
    if (!appState.logFiles.some((f) => f.name === appState.selectedLog) && appState.logFiles.length) {
      appState.selectedLog = appState.logFiles[0].name;
    }
    return fetchSelectedOpLog();
  });
}

async function fetchSelectedOpLog() {
  const params = new URLSearchParams({ name: appState.selectedLog, lines: String(appState.logLines) });
  if (appState.logGrep) params.set("grep", appState.logGrep);
  return loadView("/api/admin/logs/file?" + params.toString(), "读取日志失败：", (response) => {
    appState.logData = response;
    renderOpLogs();
  }, () => {
    if (appState.logAutoRefresh) pollAfter(3000, fetchSelectedOpLog);
  });
}

export function openOpLog(name) {
  appState.selectedLog = name;
  navigate("logs");
}

function renderOpLogs() {
  const main = document.getElementById("main");
  const data = appState.logData || {};
  const fileButtons = (appState.logFiles || []).map((f) => el("button", {
    className: "btn mono" + (f.name === appState.selectedLog ? " btn-active" : ""),
    text: f.name + (f.exists ? " (" + fmtBytes(f.size) + ")" : " (未生成)"),
    onClick: () => { appState.selectedLog = f.name; fetchSelectedOpLog(); },
  }));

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

  const metaText = data.exists
    ? ("文件: " + data.file + " · 大小: " + fmtBytes(data.size) + " · 更新: " + (data.mtime || "-") + (data.total_matched == null ? " · 显示末尾 " + data.lines.length : " · 匹配 " + data.total_matched) + " 行" + (data.truncated ? "（已截断仅显示末尾）" : ""))
    : ("文件 " + (data.file || appState.selectedLog) + " 尚未生成。");

  const logBody = data.exists && (data.lines || []).length
    ? el("pre", { className: "code-block", text: data.lines.join("\n") })
    : el("div", { className: "muted small", text: data.error ? ("读取失败: " + data.error) : "暂无日志内容。" });

  main.replaceChildren(
    el("div", { className: "row" },
      el("div", null,
        el("h1", { text: "服务端运维日志查看器" }),
        el("div", { className: "muted small", text: "严格白名单读取 sync.log / gc.log / gitnexus-mcp.log / index/*.log，自动脱敏" })
      )
    ),
    el("div", { className: "card stack" },
      el("div", { className: "flex" }, fileButtons),
      toolbar,
      el("div", { className: "muted small mono", text: metaText }),
      logBody
    )
  );
}
