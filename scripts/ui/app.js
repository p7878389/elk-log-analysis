import { TOKEN_KEY, appState, logout, navigate, registerPages, showLogin, verifyAndEnter } from "./console.js";
import { loadOverview } from "./overview.js";
import { loadCalls } from "./calls.js";
import { loadAdminAudit } from "./audit.js";
import { loadOpLogs } from "./logs.js";

import { loadMembers } from "./members.js";
import { loadWorkbench } from "./workbench.js";
import { loadStorage } from "./storage.js";
import { loadGc, loadTasks, resetSelectedTask } from "./maintenance.js";

registerPages({ workbench: loadWorkbench, storage: loadStorage, members: loadMembers, gc: loadGc, tasks: loadTasks, overview: loadOverview, calls: loadCalls, audit: loadAdminAudit, logs: loadOpLogs });

const THEME_KEY = "elk_admin_theme";

function initTheme() {
  const saved = sessionStorage.getItem(THEME_KEY);
  const pref = window.matchMedia && window.matchMedia("(prefers-color-scheme: dark)").matches ? "dark" : "light";
  applyTheme(saved || pref);
}

function applyTheme(mode) {
  document.documentElement.setAttribute("data-theme", mode);
  sessionStorage.setItem(THEME_KEY, mode);
  const btn = document.getElementById("theme-btn");
  if (btn) btn.textContent = mode === "dark" ? "浅色主题" : "深色主题";
}

function boot() {
  initTheme();
  document.getElementById("theme-btn").addEventListener("click", () => {
    const cur = document.documentElement.getAttribute("data-theme") || "light";
    applyTheme(cur === "dark" ? "light" : "dark");
  });
  document.getElementById("logout-btn").addEventListener("click", () => logout("已退出登录"));
  document.getElementById("login-form").addEventListener("submit", (ev) => {
    ev.preventDefault();
    const val = document.getElementById("token-input").value;
    if (!val || !val.trim()) return;
    verifyAndEnter(val);
  });
  document.querySelectorAll(".nav-btn").forEach((btn) => {
    btn.addEventListener("click", () => {
      if (btn.dataset.page === "calls") {
        if (appState.callsFilter.from_overview && appState.callsSavedFilter) {
          appState.callsFilter = Object.assign({}, appState.callsSavedFilter);
          appState.callsSavedFilter = null;
        }
        appState.callsFilter.event_id = "";
        appState.callsFilter.from_overview = false;
      } else if (btn.dataset.page === "tasks" && appState.page === "tasks") {
        resetSelectedTask();
      }
      navigate(btn.dataset.page);
    });
  });
  const savedToken = sessionStorage.getItem(TOKEN_KEY);
  if (savedToken) {
    verifyAndEnter(savedToken);
  } else {
    showLogin("");
  }
}

document.addEventListener("DOMContentLoaded", boot);
