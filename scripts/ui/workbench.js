import {appState, navigate, writeView} from "./console.js";
import {showTask} from "./maintenance.js";
import {el} from "./dom.js";

const tools = {
  elk_search:"日志检索", elk_trace:"全链路追踪", elk_agg:"聚合趋势", elk_indices:"索引清单",
  elk_fields:"字段查询", elk_query_dsl:"只读 DSL", elk_ping:"环境探活",
  code_locate:"源码定位", code_services:"服务映射", code_repos:"仓库清单",
  prepare:"准备工作树", clone:"克隆仓库"
};
const keys = {
  elk_search:["query","host","service","since","until","level","index","related","size","columns"],
  elk_trace:["trace_id","since","until","index","related","size"],
  elk_agg:["field","interval","since","until","host","index"], elk_indices:["pattern"], elk_fields:["index","grep"],
  elk_query_dsl:["api","body","index","since","until"], elk_ping:[],
  code_locate:["host","repo","module","stack"], code_services:["host","service","grep"], code_repos:["grep"],
  prepare:["repo","branch","commit"],clone:["git_url","branch","access_token"]
};
const titles = {query:"查询",host:"主机",service:"服务",since:"起始时间",until:"结束时间",level:"级别",index:"索引",
  related:"关联索引",size:"条数",columns:"展示列",trace_id:"Trace ID",field:"聚合字段",interval:"时间间隔",pattern:"索引模式",
  grep:"名称过滤",api:"API",body:"DSL JSON",repo:"仓库",module:"模块",stack:"异常堆栈",branch:"分支",commit:"提交",
  git_url:"GitLab URL",access_token:"临时 Token"};
const requiredKeys = {
  elk_trace: new Set(["trace_id"]),
  elk_query_dsl: new Set(["body"]),
  code_locate: new Set(["stack"]),
  prepare: new Set(["repo"]),
  clone: new Set(["git_url", "access_token"]),
};
const button = (text,action) => el("button",{className:"btn",text,type:"button",onClick:action});

export function fromAudit(item, mode) {
  appState.investigation = {mode, env:item.env, audit:true, estimated:item.window_estimated, args:mode==="elk_trace" ? {trace_id:item.ref_trace_id,...item.ref_window} :
    {host:item.ref_host || "",repo:item.ref_repo || ""}};
  navigate("workbench");
}

export function loadWorkbench() {
  const ctx = appState.investigation ||= {mode:"elk_search",args:{}};
  if (!tools[ctx.mode] || (!ctx.mode.startsWith("elk_") && !appState.me.user.code)) {
    ctx.mode = "elk_search";
    ctx.args = {};
  }
  writeView("tool","POST",{name:"elk_envs",arguments:{}},catalog=>{
    const resolved = catalog.environments.find(e=>e.name===ctx.env || e.aliases?.includes(ctx.env));
    ctx.env = resolved ? resolved.name : (catalog.default || catalog.environments[0]?.name || "");
    render(ctx,catalog);
  });
}

function render(ctx,catalog) {
  const main = document.getElementById("main");
  const form = el("form",{className:"card stack"});
  const output = el("section",{className:"card stack","aria-live":"polite"});
  const inputs = {};
  const mode = ctx.mode;
  const build = el("input",{type:"checkbox",checked:ctx.args.index !== false});
  const collectArgs = () => {
    const saved = {};
    for (const [k, input] of Object.entries(inputs)) {
      if (k !== "access_token" && input.value) saved[k] = input.value;
    }
    if (mode === "clone" || mode === "prepare") saved.index = build.checked;
    return saved;
  };
  const change = (nextMode, args={}) => {
    ctx.mode = nextMode;
    ctx.args = args;
    render(ctx, catalog);
  };
  const env = el("select",{"aria-label":"环境",onChange:e=>{
    ctx.env = e.target.value;
    ctx.args = collectArgs();
    render(ctx, catalog);
  }},
    catalog.environments.map(v=>el("option",{value:v.name,text:v.name+(v.production?"（生产）":""),selected:v.name===ctx.env})));
  const modeChoice = el("select",{"aria-label":"排障工具",onChange:e=>change(e.target.value)},
    Object.entries(tools).filter(([k])=>k.startsWith("elk_") || appState.me.user.code)
      .map(([k,text])=>el("option",{value:k,text,selected:k===mode})));
  main.replaceChildren(el("h1",{text:"日志与源码工作台"}),form,output);
  form.append(el("div",{className:"flex"},el("label",null,"环境 ",env),el("label",null,"工具 ",modeChoice),
    ctx.audit ? button("返回原调用列表",()=>{
      ctx.audit = false;
      navigate("calls");
    }) : null));
  if (ctx.audit && mode==="elk_trace" && ctx.args.since) form.append(el("p",{text:ctx.estimated ? "时间范围根据审计时间前后各 15 分钟估算，可修改。" : "已恢复原查询时间范围，可修改。"}));
  const reqSet = requiredKeys[mode];
  for (const k of keys[mode]) {
    const value = ctx.args[k] || (k==="body" ? '{"query":{"match_all":{}}}' : "");
    const choices = k==="related" ? ["auto","merge","off"] : k==="api" ? ["_search","_count"] : null;
    const isRequired = Boolean(reqSet && reqSet.has(k));
    inputs[k] = choices ? el("select",null,choices.map(v=>el("option",{value:v,text:v,selected:v===value}))) :
      ["body","stack"].includes(k) ? el("textarea",{rows:6,value,required:isRequired}) :
      el("input", Object.assign(
        {type:k==="access_token"?"password":k==="size"?"number":"text",value,autocomplete:"off",required:isRequired},
        k==="size" ? {min:1,step:1} : null
      ));
    form.append(el("label",null,titles[k],inputs[k]));
  }
  const slow = el("input",{type:"checkbox"});
  if (["elk_search","elk_trace","elk_query_dsl","elk_agg"].includes(mode))
    form.append(el("label",null,slow,"允许慢查询"));
  const raw = el("input",{type:"checkbox"});
  if (mode==="elk_search" || mode==="elk_trace") form.append(el("label",null,raw,"显示脱敏后的原始字段"));
  if (mode==="clone" || mode==="prepare") form.append(el("label",null,build,"准备工作树后构建索引"));
  const production = catalog.environments.find(v=>v.name===ctx.env)?.production;
  const needsEnv = mode!=="code_repos";
  const probesEnvironment = needsEnv && mode !== "code_services";
  const prohibited = probesEnvironment && production && !appState.me.user.prod;
  const submitBtn = el("button",{className:"btn btn-primary",text:prohibited?"缺少生产权限":"执行",type:"submit",disabled:prohibited});
  form.append(submitBtn);
  function showOutputError(msg) {
    output.replaceChildren(el("div",{className:"alert alert-error",text:msg}));
  }
  function confirmEnv(args) {
    if (!production || !probesEnvironment) return true;
    if (prohibited || !confirm("确认访问生产环境 "+ctx.env+"？")) return false;
    args.confirm_production=true;
    return true;
  }
  let submitting = false;
  form.onsubmit = e=>{
    e.preventDefault();
    if (submitting) return;
    const args = needsEnv ? {env:ctx.env} : {};
    for (const [k,input] of Object.entries(inputs)) {
      const trimmed = input.value.trim();
      if (!trimmed) {
        if (reqSet && reqSet.has(k)) {
          showOutputError("请填写必填项：" + titles[k]);
          return;
        }
        continue;
      }
      if (k === "size") {
        const n = Number(trimmed);
        if (!Number.isInteger(n) || n < 1) {
          showOutputError("条数（size）必须是大于等于 1 的整数");
          return;
        }
        args[k] = n;
      } else if (k === "body") {
        try {
          const parsed = JSON.parse(trimmed);
          if (!parsed || typeof parsed !== "object" || Array.isArray(parsed)) {
            showOutputError("DSL 必须是有效的 JSON 对象");
            return;
          }
          args[k] = parsed;
        } catch {
          showOutputError("DSL 必须是有效的 JSON");
          return;
        }
      } else {
        args[k] = trimmed;
      }
    }
    if (!confirmEnv(args)) return;
    if (raw.checked) args.json=true;
    if (slow.checked) args.allow_slow=true;
    submitting = true;
    submitBtn.disabled = true;
    submitBtn.textContent = "执行中...";
    output.replaceChildren(el("div",{className:"muted small",text:"正在执行..."}));
    const hooks = {
      onError: err => showOutputError("操作失败：" + err.message),
      onSettled: () => {
        submitting = false;
        submitBtn.disabled = prohibited;
        submitBtn.textContent = prohibited ? "缺少生产权限" : "执行";
      },
    };
    if (mode==="clone" || mode==="prepare") {
      args.index = build.checked;
      if (mode==="clone") inputs.access_token.value="";
      writeView(mode==="clone"?"repos/clone":"code/prepare","POST",args,task=>showTask(task.id),hooks);
      return;
    }
    writeView("tool","POST",{name:mode,arguments:args},result=>{
      output.replaceChildren();
      if (result.rows) {
        output.append(el("h2",{text:"命中 "+result.total+" 条 · "+result.took+" ms"}));
        for (const note of result.notes) output.append(el("pre",{className:"code-block",text:note}));
        for (const row of result.rows) {
          const card=el("section",{className:"card stack"},el("strong",{text:[row.time || row.timestamp,row.level,row.host].join(" · ")}),
            el("pre",{className:"code-block",text:row.message}));
          if (row.columns) card.append(el("pre",{className:"code-block",text:JSON.stringify(row.columns,null,2)}));
          if (row.source) card.append(el("details",null,el("summary",{text:"原始字段"}),el("pre",{className:"code-block",text:row.source})));
          if (row.trace && mode!=="elk_trace") card.append(button("追踪 "+row.trace,()=>change("elk_trace",{trace_id:row.trace})));
          if (row.stack) {
            card.append(el("details",null,el("summary",{text:"异常堆栈"}),el("pre",{className:"code-block",text:row.stack})));
            if (appState.me.user.code) card.append(button("定位此行源码",()=>change("code_locate",{host:row.host,stack:row.stack})));
          }
          output.append(card);
        }
      } else if (result.buckets) {
        const max = Math.max(1,...result.buckets.map(b=>b.count));
        output.append(el("h2",{text:result.trend?"时间趋势":"Top N"}));
        for (const note of result.notes) output.append(el("p",{text:note}));
        for (const b of result.buckets) output.append(el("div",null,b.label+" · "+b.count+" ",
          el("progress",{max,value:b.count}),b.top?.length ? " " + b.top.map(t=>t.label+" "+t.count).join(" / ") : ""));
      } else if (result.indices) {
        for (const r of result.indices) output.append(el("div",{className:"row"},
          button(r.name,()=>change("elk_fields",{index:r.name})),r.health+" · "+r.docs+" 条 · "+r.size));
        if (!result.indices.length) output.textContent="没有匹配索引";
      } else if (result.fields) {
        for (const [name,type] of result.fields) output.append(el("div",{className:"row"},el("code",{text:name}),type));
        if (!result.fields.length) output.textContent="没有匹配字段";
      } else {
        output.append(el("pre",{className:"code-block",text:result.text}));
        if (result.commit) {
          const prepBtn = button("为此提交准备索引",()=>{
            const target={env:ctx.env,repo:result.repo,branch:result.branch,commit:result.commit};
            if (!confirmEnv(target)) return;
            prepBtn.disabled = true;
            writeView("code/prepare","POST",target,t=>showTask(t.id),{
              onError: err => showOutputError("操作失败：" + err.message),
              onSettled: () => { prepBtn.disabled = false; },
            });
          });
          output.append(prepBtn);
        }
      }
    },hooks);
  };
}
