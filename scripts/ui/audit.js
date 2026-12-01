import { appState, loadView } from "./console.js";
import { showTask } from "./maintenance.js";
import { el, pill } from "./dom.js";

export async function loadAdminAudit() {
  const f = appState.auditFilter;
  const params = new URLSearchParams({ days: String(f.days), page: String(f.page) });
  if (f.task_id) params.set("task_id", f.task_id);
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
      el("td", null, r.phase === "accepted" ? pill("已受理", "muted") : r.ok ? pill("成功", "success") : pill("拒绝/失败", "error")),
      el("td", null, r.task_id ? el("button", {className:"link-btn mono", text:r.task_id,onClick:()=>showTask(r.task_id)}) : "-"),
      el("td", { className: "small muted", text: [r.operation_id || "", r.detail || "", r.diff ? JSON.stringify(r.diff) : ""].filter(Boolean).join(" · ") || "-" })
    ));
  }
  const filter = appState.auditFilter;
  const actor = el("input",{placeholder:"操作者",value:filter.actor});
  const action = el("input",{placeholder:"动作，例如 token.rotate",value:filter.action});
  const days = el("select",{"aria-label":"审计时间范围"},[1,7,30].map(n=>el("option",{value:n,text:"近 "+n+" 天",selected:n===filter.days})));
  const filters = el("form",{className:"flex",onSubmit:event=>{
    event.preventDefault();
    Object.assign(filter,{actor:actor.value.trim(),action:action.value.trim(),days:Number(days.value),page:1});
    loadAdminAudit();
  }},actor,action,days,el("button",{className:"btn",text:"筛选",type:"submit"}));
  const pages = Math.max(1, Math.ceil((data.total || 0) / (data.page_size || 50)));
  const prevBtn = el("button", {
    className: "btn",
    text: "上一页",
    disabled: filter.page <= 1,
    onClick: () => {
      filter.page = Math.max(1, Math.min(pages, filter.page - 1));
      loadAdminAudit();
    },
  });
  const nextBtn = el("button", {
    className: "btn",
    text: "下一页",
    disabled: filter.page >= pages,
    onClick: () => {
      filter.page = Math.min(pages, filter.page + 1);
      loadAdminAudit();
    },
  });
  main.replaceChildren(
    el("div", { className: "row" },
      el("div", null,
        el("h1", { text: "管理变更审计（admin_audit.log）" }),
        el("div", { className: "muted small", text: "独立于 mcp.log 持久化的授权、撤权、轮换、GC、同步与修复审计" })
      ),
      appState.auditFilter.task_id ? el("button", {className:"btn",text:"解除任务筛选",onClick:()=>{
        delete appState.auditFilter.task_id;
        appState.auditFilter.page = 1;
        loadAdminAudit();
      }}) : null,
      el("button", { className: "btn", text: "刷新", onClick: () => loadAdminAudit() })
    ),
    filters,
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
        : el("div", { className: "muted small", text: "暂无匹配的管理变更记录。" })
    ),
    el("div",{className:"flex"},prevBtn,el("span",{text:"第 "+filter.page+" / "+pages+" 页"}),nextBtn)
  );
}
