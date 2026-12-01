import { appState, loadView, navigate, pollAfter } from "./console.js";
import { el, pill, fmtBytes, fmtUptime, toast } from "./dom.js";
import { openOpLog } from "./logs.js";

function snapBadge(snap) {
  if (!snap) return pill("未探测", "muted");
  if (snap.refreshing && !snap.data) return pill("采集中...", "primary");
  if (snap.status === "fresh") return pill("有效 · " + (snap.collected_at || "").slice(11), "success");
  if (snap.status === "stale") return pill("过期 · " + (snap.collected_at || "").slice(11), "warning");
  if (snap.status === "error") return pill("采集失败", "error");
  return pill("待采集", "muted");
}

export async function loadOverview(forceRefresh) {
  const main = document.getElementById("main");
  if (!appState.overview) {
    main.replaceChildren(el("div", { className: "card muted", text: "正在加载总览快照..." }));
  }
  const url = forceRefresh ? "/api/admin/overview?refresh=1" : "/api/admin/overview";
  return loadView(url, "加载总览失败：", (response) => {
    appState.overview = response;
    renderOverview();
    const snaps = appState.overview.snapshots || {};
    const anyRefreshing = Object.values(snaps).some((s) => s && (s.refreshing || s.status === "unprobed"));
    if (anyRefreshing && appState.page === "overview") {
      pollAfter(1800, () => loadOverview(false));
    }
  });
}

function renderOverview() {
  const data = appState.overview;
  if (!data) return;
  const main = document.getElementById("main");
  const srv = data.server || {};
  const gn = data.gitnexus || {};
  const sch = data.schedulers || {};
  const snaps = data.snapshots || {};
  const stSnap = snaps.storage || {};
  const callSnap = snaps.calls_24h || {};
  const elkSnap = snaps.elk_connectivity || {};

  const topRow = el("div", { className: "row" },
    el("div", null,
      el("h1", { text: "总览与服务状态" }),
      el("div", { className: "muted small", text: "首屏仅读取轻量状态与后台快照，不阻塞目录扫描；生产环境永不自动探活" })
    ),
    el("div", { className: "flex" },
      el("button", { className: "btn", text: "刷新快照", onClick: () => { toast("已触发后台刷新快照"); loadOverview(true); } }),
      el("button", { className: "btn btn-primary", text: "查看调用审计 →", onClick: () => navigate("calls") })
    )
  );

  // 4 个 KPI 卡片
  const elkCard = el("div", { className: "card stack" },
    el("div", { className: "row" }, el("span", { className: "muted small", text: "ELK 环境连通" }), snapBadge(elkSnap)),
    elkSnap.data
      ? el("div", { className: "kpi-val", text: elkSnap.data.non_prod_ok + " / " + elkSnap.data.non_prod_total + " 非生产可用" })
      : el("div", { className: "kpi-val muted", text: elkSnap.status === "error" ? "探测失败" : "待采集" }),
    el("div", {
      className: "muted small",
      text: elkSnap.data
        ? ("默认环境: " + (elkSnap.data.default_env || "-") + " · 生产保护: " + elkSnap.data.prod_count + " 个（不自动探活）")
        : (elkSnap.error || "首次访问已触发后台单飞探活")
    })
  );

  const callData = callSnap.data;
  const callCov = callData && callData.coverage;
  const callCard = el("div", { className: "card stack" },
    el("div", { className: "row" }, el("span", { className: "muted small", text: "近 24h MCP 调用" }), snapBadge(callSnap)),
    callData
      ? el("div", { className: "kpi-val", text: String(callData.summary.total) + " 次" })
      : el("div", { className: "kpi-val muted", text: callSnap.status === "error" ? "采集失败" : "待采集" }),
    el("div", {
      className: "muted small",
      text: callData
        ? ("失败 " + callData.summary.fail + " (" + callData.summary.fail_rate + "%) · P95 " + callData.summary.p95_ms + "ms · 自愈 " + callData.summary.healed_total)
        : (callSnap.error || "正在后台聚合 mcp.log")
    }),
    callCov && callCov.status !== "full"
      ? pill(callCov.label, callCov.status === "empty" ? "muted" : "warning")
      : null
  );

  const stData = stSnap.data;
  const diskCard = el("div", { className: "card stack" },
    el("div", { className: "row" }, el("span", { className: "muted small", text: "磁盘与缓存空间" }), snapBadge(stSnap)),
    stData
      ? el("div", { className: "kpi-val", text: fmtBytes(stData.worktrees_bytes + stData.repos_bytes) })
      : el("div", { className: "kpi-val muted", text: stSnap.status === "error" ? "采集失败" : "待采集" }),
    el("div", {
      className: "muted small",
      text: stData
        ? ("worktrees " + fmtBytes(stData.worktrees_bytes) + " · 仓库 " + fmtBytes(stData.repos_bytes) + " · 分区已用 " + stData.disk_used_pct + "%")
        : (stSnap.error || "正在后台单飞扫描目录")
    })
  );

  const idxCard = el("div", { className: "card stack" },
    el("div", { className: "row" }, el("span", { className: "muted small", text: "仓库与 GitNexus 索引" }), snapBadge(stSnap)),
    stData
      ? el("div", { className: "kpi-val", text: stData.repo_count + " 仓库 · " + (stData.worktree_counts.fresh || 0) + " 就绪" })
      : el("div", { className: "kpi-val muted", text: stSnap.status === "error" ? "采集失败" : "待采集" }),
    el("div", {
      className: "muted small",
      text: stData
        ? ("构建中 " + (stData.worktree_counts.building || 0) + " · 失败 " + (stData.worktree_counts.failed || 0) + " · 残留 " + (stData.worktree_counts.residue || 0))
        : (stSnap.error || "等待存储快照完成")
    })
  );

  const kpiGrid = el("div", { className: "grid grid-4" }, elkCard, callCard, diskCard, idxCard);

  // 核心进程 & 后台调度
  const procCard = el("div", { className: "card stack" },
    el("div", { className: "row" },
      el("h2", { text: "核心服务与托管进程" }),
      el("span", { className: "muted small mono", text: "代码修改: " + (srv.code_mtime || "-") })
    ),
    el("div", { className: "subcard row" },
      el("div", null,
        el("strong", { text: "elk-mcp HTTP Server (pid " + srv.pid + ")" }),
        el("div", { className: "muted small mono", text: srv.scheme + "://" + srv.host + ":" + srv.port + " · 运行 " + fmtUptime(srv.uptime_sec) + " · 禁用工具 " + (srv.disabled_tools || []).length })
      ),
      srv.code_stale ? pill("运行旧代码", "warning") : pill("代码最新", "success")
    ),
    el("div", { className: "subcard row" },
      el("div", null,
        el("strong", { text: "托管 GitNexus MCP" }),
        el("div", { className: "muted small mono", text: gn.enabled ? ("127.0.0.1:" + gn.port + " · pid " + (gn.pid || "-") + " · 重启 " + gn.restarts + " 次") : "未启用（ELK_GITNEXUS_MCP=0）" })
      ),
      el("div", { className: "flex" },
        gn.enabled ? (gn.pid ? pill("运行中", "success") : pill(gn.error || "未就绪", "warning")) : pill("关闭", "muted"),
        el("button", { className: "link-btn", text: "查看日志", onClick: () => openOpLog("gitnexus-mcp.log") })
      )
    ),
    el("div", { className: "subcard row" },
      el("div", null,
        el("strong", { text: "管理写接口同源策略" }),
        el("div", { className: "muted small mono", text: srv.write_enabled ? (srv.admin_origin_source + ": " + (srv.admin_origin || []).join(", ")) : "未配置公开 Origin（仅只读）" })
      ),
      srv.write_enabled ? pill("已配置", "success") : pill("仅只读", "warning")
    )
  );

  const rs = sch.repo_sync || {};
  const wr = sch.worktree_refresh || {};
  const gc = sch.gc || {};
  const onDemand = Object.keys(sch.on_demand_clones || {});
  const schedCard = el("div", { className: "card stack" },
    el("div", { className: "row" }, el("h2", { text: "后台调度器状态" }), el("span", { className: "muted small", text: "4 个内置守护线程" })),
    el("div", { className: "grid grid-2" },
      el("div", { className: "subcard" },
        el("div", { className: "row" }, el("strong", { text: "GitLab 仓库同步" }), rs.enabled ? (rs.running ? pill("同步中", "primary") : pill("已启用", "success")) : pill("未配置", "muted")),
        el("div", { className: "muted small", text: rs.enabled ? ("上次: " + (rs.last_finished || "尚未同步") + " · 下次: " + (rs.next_run || "-")) : "未设置 ELK_GITLAB_URL" })
      ),
      el("div", { className: "subcard" },
        el("div", { className: "row" }, el("strong", { text: "Worktree 自动刷新" }), wr.enabled ? pill("每 " + wr.interval_sec + "s", "success") : pill("关闭", "muted")),
        el("div", { className: "muted small", text: "自动推进闲置分支副本并增量更新索引" })
      ),
      el("div", { className: "subcard" },
        el("div", { className: "row" }, el("strong", { text: "按需 Clone 队列" }), pill(onDemand.length + " 项", onDemand.length ? "primary" : "muted")),
        el("div", { className: "muted small", text: onDemand.length ? onDemand.join(", ") : "当前无进行中或失败项" })
      ),
      el("div", { className: "subcard" },
        el("div", { className: "row" }, el("strong", { text: "闲置空间 GC 策略" }), pill("分支 " + gc.branch_days + "d / Exact " + gc.exact_days + "d", "muted")),
        el("div", { className: "muted small", text: "租约保护: " + gc.lease_sec + "s" })
      )
    )
  );

  // 最近失败与自愈事件（与调用审计共享同一事件 ID）
  const incidents = (callData && callData.recent_incidents) || [];
  const incTable = buildIncidentsTable(incidents);
  const incCard = el("div", { className: "card stack" },
    el("div", { className: "row" },
      el("h2", { text: "最近失败与运行时自愈事件（近 24h）" }),
      el("button", { className: "link-btn", text: "进入调用审计 →", onClick: () => navigate("calls") })
    ),
    callCov && callCov.status !== "full"
      ? el("div", { className: "alert alert-warn", text: "覆盖说明：" + callCov.label + (callCov.earliest_ts ? "（最早可读记录：" + callCov.earliest_ts + "）" : "") })
      : null,
    incTable
  );

  main.replaceChildren(topRow, kpiGrid, el("div", { className: "grid grid-2" }, procCard, schedCard), incCard);
}

function buildIncidentsTable(incidents) {
  if (!incidents.length) {
    return el("div", { className: "muted small", text: "近 24 小时暂无失败或自愈事件。" });
  }
  const tbody = el("tbody");
  for (const r of incidents) {
    const statusBadge = !r.ok ? pill(r.cat || "error", "error") : pill("自愈", "primary");
    const summaryText = !r.ok
      ? (r.err || "调用失败")
      : ((r.healed || []).map((h) => h.kind + (h.detail ? ":" + h.detail : "")).join(", ") || "已自愈");
    const tr = el("tr", null,
      el("td", { className: "mono muted", text: r.ts || "-" }),
      el("td", { className: "mono", text: r.user || "(未具名)" }),
      el("td", { className: "mono", text: r.tool || "-" }),
      el("td", { className: "mono", text: r.env || "-" }),
      el("td", null, statusBadge),
      el("td", { className: "muted", text: summaryText }),
      el("td", null, el("button", {
        className: "link-btn",
        text: "查看调用 →",
        onClick: () => inspectEventFromOverview(r),
      }))
    );
    tbody.append(tr);
  }
  return el("div", { className: "table-wrap" },
    el("table", null,
      el("thead", null, el("tr", null,
        el("th", { text: "时间" }),
        el("th", { text: "成员" }),
        el("th", { text: "工具" }),
        el("th", { text: "环境" }),
        el("th", { text: "状态/分类" }),
        el("th", { text: "摘要" }),
        el("th", { text: "定位" })
      )),
      tbody
    )
  );
}

function inspectEventFromOverview(rec) {
  appState.callsSavedFilter = Object.assign({}, appState.callsFilter);
  appState.callsFilter = {
    days: 7,
    hours: 24,
    user: rec.user || "",
    tool: rec.tool || "",
    env: rec.env || "",
    cat: "",
    ok: "",
    event_id: rec.id || "",
    page: 1,
    page_size: 50,
    from_overview: true,
  };
  navigate("calls");
}
