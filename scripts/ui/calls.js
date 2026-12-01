import {fromAudit} from "./workbench.js";
import { appState, loadView, navigate } from "./console.js";
import { el, pill } from "./dom.js";

export async function loadCalls() {
  const f = appState.callsFilter;
  const params = new URLSearchParams();
  if (f.hours) params.set("hours", String(f.hours));
  else params.set("days", String(f.days || 7));
  if (f.user) params.set("user", f.user);
  if (f.tool) params.set("tool", f.tool);
  if (f.env) params.set("env", f.env);
  if (f.cat) params.set("cat", f.cat);
  if (f.ok) params.set("ok", f.ok);
  if (f.event_id) params.set("event_id", f.event_id);
  params.set("page", String(f.page || 1));
  params.set("page_size", String(f.page_size || 50));

  return loadView("/api/admin/logs/calls?" + params.toString(), "加载调用审计失败：", (response) => {
    appState.callsData = response;
    document.getElementById("nav-calls-badge").textContent = String(appState.callsData.summary.total);
    renderCalls();
  });
}

function renderCalls() {
  const data = appState.callsData;
  if (!data) return;
  const main = document.getElementById("main");
  const f = appState.callsFilter;
  const cov = data.coverage || {};
  const sum = data.summary || {};

  const header = el("div", { className: "row" },
    el("div", null,
      el("h1", { text: "MCP 调用审计（mcp.log）" }),
      el("div", { className: "muted small", text: "结构化统计所有 MCP 工具调用、权限拒绝与 /gitnexus/mcp 代理记录" })
    ),
    el("div", { className: "flex" },
      f.from_overview ? el("button", {
        className: "btn",
        text: "← 返回总览",
        onClick: () => {
          if (appState.callsSavedFilter) appState.callsFilter = appState.callsSavedFilter;
          navigate("overview");
        },
      }) : null,
      ...[
        { label: "近 24 小时", hours: 24, days: null },
        { label: "近 7 天", hours: null, days: 7 },
        { label: "近 30 天", hours: null, days: 30 },
      ].map((opt) => el("button", {
        className: "btn" + ((opt.hours && f.hours === opt.hours) || (!opt.hours && !f.hours && f.days === opt.days) ? " btn-active" : ""),
        text: opt.label,
        onClick: () => {
          f.hours = opt.hours;
          f.days = opt.days || 7;
          f.event_id = "";
          f.page = 1;
          loadCalls();
        },
      }))
    )
  );

  // 覆盖窗口诚实提示条
  const covText = cov.status === "empty"
    ? "暂无可用记录（mcp.log 为空或尚未生成）。"
    : ("覆盖状态：" + cov.label + " · 请求窗口 " + cov.requested_since + " ~ " + cov.requested_until +
       " · 现存最早记录 " + (cov.earliest_ts || "-") + " · 最晚 " + (cov.latest_ts || "-"));
  const covBanner = el("div", {
    className: "alert " + (cov.status === "full" ? "alert-info" : "alert-warn"),
    text: covText,
  });

  // KPI
  const suffix = cov.status === "partial" ? "（仅统计现存日志）" : "";
  const kpis = el("div", { className: "grid grid-4" },
    el("div", { className: "card" }, el("div", { className: "muted small", text: "总调用次数" + suffix }), el("div", { className: "kpi-val", text: String(sum.total || 0) })),
    el("div", { className: "card" }, el("div", { className: "muted small", text: "失败次数 / 失败率" }), el("div", { className: "kpi-val", text: (sum.fail || 0) + " (" + (sum.fail_rate || 0) + "%)" })),
    el("div", { className: "card" }, el("div", { className: "muted small", text: "平均 / P95 耗时" }), el("div", { className: "kpi-val", text: (sum.avg_ms || 0) + " / " + (sum.p95_ms || 0) + " ms" })),
    el("div", { className: "card" }, el("div", { className: "muted small", text: "运行时自愈次数" }), el("div", { className: "kpi-val", text: String(sum.healed_total || 0) }))
  );

  // 3 聚合面板
  const toolMax = Math.max(1, ...(data.by_tool || []).map((x) => x.total));
  const toolPanel = el("div", { className: "card stack" },
    el("h2", { text: "工具调用 Top" }),
    (data.by_tool || []).length
      ? (data.by_tool || []).slice(0, 8).map((row) => el("div", { className: "stack" },
          el("div", { className: "row mono small" },
            el("button", { className: "link-btn mono", text: row.tool, onClick: () => { f.tool = row.tool; f.event_id = ""; f.page = 1; loadCalls(); } }),
            el("span", { text: row.total + " 次 (失败 " + row.fail + " · 均 " + row.avg_ms + "ms)" })
          ),
          el("div", { className: "bar-track" }, el("div", { className: "bar-fill", style: { width: Math.round(100 * row.total / toolMax) + "%" } }))
        ))
      : el("div", { className: "muted small", text: "暂无数据" })
  );

  const catPanel = el("div", { className: "card stack" },
    el("h2", { text: "失败错误分类" }),
    (data.by_cat || []).length
      ? (data.by_cat || []).map((row) => el("div", { className: "row small" },
          el("button", { className: "link-btn mono", text: row.cat, onClick: () => { f.cat = row.cat; f.ok = "false"; f.event_id = ""; f.page = 1; loadCalls(); } }),
          pill(row.count + " 次", row.cat === "internal" ? "error" : "warning")
        ))
      : el("div", { className: "muted small", text: "当前窗口无失败记录" })
  );

  const userPanel = el("div", { className: "card stack" },
    el("h2", { text: "按成员调用与生产审计" }),
    (data.by_user || []).length
      ? (data.by_user || []).slice(0, 10).map((row) => el("div", { className: "row mono small" },
          el("button", { className: "link-btn mono", text: row.user, onClick: () => { if (!row.user.startsWith("(")) { f.user = row.user; f.event_id = ""; f.page = 1; loadCalls(); } } }),
          el("span", { className: "muted", text: "共 " + row.total + " · 失败 " + row.fail + " · 生产 " + row.prod_calls })
        ))
      : el("div", { className: "muted small", text: "暂无数据" })
  );

  // 筛选条
  const userInput = el("input", { value: f.user, placeholder: "成员名 (user)" });
  const toolInput = el("input", { value: f.tool, placeholder: "工具名 (tool)" });
  const envInput = el("input", { value: f.env, placeholder: "环境 (env)" });
  const catInput = el("input", { value: f.cat, placeholder: "错误类 (cat)" });
  const okSelect = el("select", null,
    el("option", { value: "", text: "全部结果", selected: f.ok === "" }),
    el("option", { value: "false", text: "仅看失败", selected: f.ok === "false" }),
    el("option", { value: "true", text: "仅看成功", selected: f.ok === "true" })
  );
  const filterForm = el("form", {
    className: "card flex",
    onSubmit: (ev) => {
      ev.preventDefault();
      f.user = userInput.value.trim();
      f.tool = toolInput.value.trim();
      f.env = envInput.value.trim();
      f.cat = catInput.value.trim();
      f.ok = okSelect.value;
      f.event_id = "";
      f.page = 1;
      loadCalls();
    },
  },
    userInput, toolInput, envInput, catInput, okSelect,
    el("button", { type: "submit", className: "btn btn-primary", text: "筛选" }),
    el("button", {
      type: "button",
      className: "btn",
      text: "重置",
      onClick: () => {
        f.user = ""; f.tool = ""; f.env = ""; f.cat = ""; f.ok = ""; f.event_id = ""; f.page = 1;
        loadCalls();
      },
    }),
    f.event_id ? pill("已定位事件: " + f.event_id, "primary") : null
  );

  // 明细表
  const tbody = el("tbody");
  for (const item of data.items || []) {
    const detailBox = el("div", { className: "detail-box stack hidden" });
    detailBox.append(
      el("div", { className: "mono small muted", text: "事件 ID: " + item.id + " · 参数键名: " + (item.args || []).join(", ") })
    );
    if (item.err) detailBox.append(el("pre", { className: "code-block", text: item.err }));
    if (item.where) detailBox.append(el("div", { className: "mono small", text: "代码位置: " + item.where }));
    if (item.healed && item.healed.length) {
      detailBox.append(el("div", { className: "mono small", text: "自愈事件: " + JSON.stringify(item.healed) }));
    }
    const refs = [];
    if (item.ref_trace_id) refs.push("ref_trace_id=" + item.ref_trace_id);
    if (item.ref_host) refs.push("ref_host=" + item.ref_host);
    if (item.ref_repo) refs.push("ref_repo=" + item.ref_repo);
    detailBox.append(el("div", { className: "mono small muted", text: refs.length ? ("定位引用: " + refs.join(" · ")) : "无业务定位引用" }));

    if (item.ref_trace_id) detailBox.append(el("button",{className:"btn",text:"追踪业务日志",onClick:()=>fromAudit(item,"elk_trace")}));
    if (appState.me.user.code && (item.ref_repo || item.ref_host)) detailBox.append(el("button",{className:"btn",text:"打开源码定位",onClick:()=>fromAudit(item,"code_locate")}));
    const tr = el("tr", { className: f.event_id && item.id === f.event_id ? "row-highlight" : "" },
      el("td", { className: "mono muted", text: item.ts || "-" }),
      el("td", { className: "mono", text: item.user || "-" }),
      el("td", { className: "mono", text: item.tool || "-" }),
      el("td", { className: "mono", text: item.env || "-" }),
      el("td", null, item.ok ? pill("ok", "success") : pill(item.cat || "err", "error")),
      el("td", { className: "mono", text: String(item.ms || 0) + "ms" }),
      el("td", null,
        el("div", { className: "flex" },
          el("span", { className: "muted", text: item.err ? item.err.slice(0, 90) : (refs.length ? refs.join(" ") : "成功") }),
          el("button", {
            className: "link-btn",
            text: "详情",
            onClick: () => detailBox.classList.toggle("hidden"),
          })
        ),
        detailBox
      )
    );
    if (f.event_id && item.id === f.event_id) detailBox.classList.remove("hidden");
    tbody.append(tr);
  }

  const totalPages = Math.max(1, Math.ceil((data.filtered_total || 0) / (data.page_size || 50)));
  const pager = el("div", { className: "row small muted" },
    el("span", { text: "匹配 " + (data.filtered_total || 0) + " 条 · 第 " + (data.page || 1) + " / " + totalPages + " 页" }),
    el("div", { className: "flex" },
      el("button", { className: "btn", text: "上一页", disabled: (data.page || 1) <= 1, onClick: () => { f.page = Math.max(1, f.page - 1); loadCalls(); } }),
      el("button", { className: "btn", text: "下一页", disabled: (data.page || 1) >= totalPages, onClick: () => { f.page = f.page + 1; loadCalls(); } })
    )
  );

  const listCard = el("div", { className: "card stack" },
    el("div", { className: "row" }, el("h2", { text: "调用明细" }), pager),
    (data.items || []).length
      ? el("div", { className: "table-wrap" },
          el("table", null,
            el("thead", null, el("tr", null,
              el("th", { text: "时间" }),
              el("th", { text: "成员" }),
              el("th", { text: "工具" }),
              el("th", { text: "环境" }),
              el("th", { text: "结果" }),
              el("th", { text: "耗时" }),
              el("th", { text: "摘要与详情" })
            )),
            tbody
          )
        )
      : el("div", { className: "muted small", text: "当前筛选条件下没有匹配记录。" })
  );

  main.replaceChildren(header, covBanner, kpis, el("div", { className: "grid grid-3" }, toolPanel, catPanel, userPanel), filterForm, listCard);
}
