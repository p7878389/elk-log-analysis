import { appState, loadView } from "./console.js";
import { el, pill } from "./dom.js";

export async function loadAdminAudit() {
  const f = appState.auditFilter;
  const params = new URLSearchParams({ days: String(f.days), page: String(f.page) });
  if (f.actor) params.set("actor", f.actor);
  if (f.action) params.set("action", f.action);
  return loadView("/api/admin/logs/audit?" + params.toString(), "加载管理变更审计失败：", (response) => {
    appState.auditData = response;
    renderAdminAudit();
  });
}

function renderAdminAudit() {
  const data = appState.auditData;
  if (!data) return;
  const main = document.getElementById("main");
  const cov = data.coverage || {};
  const tbody = el("tbody");
  for (const r of data.items || []) {
    tbody.append(el("tr", null,
      el("td", { className: "mono muted", text: r.ts || "-" }),
      el("td", { className: "mono", text: r.actor || "-" }),
      el("td", { className: "mono", text: r.action || "-" }),
      el("td", { className: "mono", text: r.target || "-" }),
      el("td", null, r.ok ? pill("成功", "success") : pill("拒绝/失败", "error")),
      el("td", { className: "mono small muted", text: r.task_id || "-" }),
      el("td", { className: "small muted", text: [r.detail || "", r.diff ? JSON.stringify(r.diff) : ""].filter(Boolean).join(" · ") || "-" })
    ));
  }
  main.replaceChildren(
    el("div", { className: "row" },
      el("div", null,
        el("h1", { text: "管理变更审计（admin_audit.log）" }),
        el("div", { className: "muted small", text: "独立于 mcp.log 持久化的授权、撤权、轮换、GC、同步与修复审计" })
      ),
      el("button", { className: "btn", text: "刷新", onClick: () => loadAdminAudit() })
    ),
    el("div", { className: "alert " + (cov.status === "full" ? "alert-info" : "alert-warn"), text: "覆盖状态：" + cov.label + (cov.earliest_ts ? "（最早：" + cov.earliest_ts + "）" : "") }),
    el("div", { className: "card stack" },
      (data.items || []).length
        ? el("div", { className: "table-wrap" }, el("table", null,
            el("thead", null, el("tr", null,
              el("th", { text: "时间" }),
              el("th", { text: "操作者" }),
              el("th", { text: "动作" }),
              el("th", { text: "目标" }),
              el("th", { text: "结果" }),
              el("th", { text: "任务 ID" }),
              el("th", { text: "详情 / 差异" })
            )),
            tbody
          ))
        : el("div", { className: "muted small", text: "暂无管理变更审计记录（第 2 批接入 Token CRUD、GC、同步等写操作后自动写入）。" })
    )
  );
}
