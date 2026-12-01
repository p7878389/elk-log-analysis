import {appState, loadView, navigate, pollAfter, writeView} from "./console.js";
import {confirmDoctor, doctorControls, doctorReport} from "./doctor.js";
import {openOpLog} from "./logs.js";
import {el, fmtBytes} from "./dom.js";

export function loadGc() {
  const main = document.getElementById("main");
  const selections = el("div",{className:"card stack"});
  const field = () => el("input",{type:"number",min:0,step:"any",placeholder:"使用服务端配置"});
  const days = field(), exact = field();
  const invalidate = () => selections.replaceChildren();
  for (const input of [days,exact]) input.addEventListener("input",invalidate);
  function preview() {
    invalidate();
    const data = {dry_run:true};
    if (days.value) data.days = Number(days.value);
    if (exact.value) data.exact_days = Number(exact.value);
    const requested = [days.value,exact.value].join("/");
    writeView("storage/gc","POST",data, snap => {
      if (requested !== [days.value,exact.value].join("/")) return;
      const choices = snap.items.map(item => {
        const box = el("input",{type:"checkbox",checked:true,value:item.name});
        selections.append(el("label",null,box,item.name+" · "+fmtBytes(item.bytes)));
        return box;
      });
      if (!choices.length) selections.append(el("p",{text:"没有符合阈值的缓存目录"}));
      else selections.append(el("button",{className:"btn",text:"执行确认的清理",onClick:e => {
        const names = choices.filter(box=>box.checked).map(box=>box.value);
        const bytes = snap.items.filter(i=>names.includes(i.name)).reduce((n,i)=>n+i.bytes,0);
        if (!names.length || !confirm("清理 "+names.length+" 项，预计 "+fmtBytes(bytes)+"？\n"+names.join("\n"))) return;
        e.currentTarget.disabled = true;
        writeView("storage/gc","POST",{preview_id:snap.preview_id,names},task=>showTask(task.id));
      }}));
    });
  }
  main.replaceChildren(el("h1",{text:"闲置缓存清理"}),el("div",{className:"card stack"},
    el("label",null,"分支闲置天数 ",days),el("label",null,"精确提交闲置天数 ",exact),
    el("button",{className:"btn",text:"预览候选",onClick:preview})),selections);
}

const labels = {queued:"排队", running:"运行中", success:"成功", failed:"失败"};
let selected = null;
export function showTask(id) {
  selected = id;
  navigate("tasks");
}
export function loadTasks() {
  if (selected) return loadView("/api/admin/tasks/"+selected,"读取任务失败：",task=>{
    const main = document.getElementById("main");
    main.replaceChildren(el("h1",{text:"任务 "+task.id}),el("p",{text:task.kind+" · "+labels[task.status]+" · "+task.actor}),
      el("div",{text:"操作参数："+JSON.stringify(task.target)}),
      el("pre",{className:"card",text:[task.audit_warning,task.error,task.kind !== "doctor" && task.result && JSON.stringify(task.result,null,2)].filter(Boolean).join("\n")}),
      el("button",{className:"btn",text:"全部任务",onClick:()=>{selected=null;loadTasks();}}));
    if (task.kind === "doctor" && task.result) main.append(doctorReport(task.result));
    main.append(el("button",{className:"btn",text:"查看任务审计",onClick:()=>{
      appState.auditFilter.task_id = task.id;
      appState.auditFilter.page = 1;
      navigate("audit");
    }}));
    const log = {gc:"gc.log",repo_sync:"sync.log"}[task.kind];
    if (log) main.append(el("button",{className:"btn",text:"查看 "+log,onClick:()=>openOpLog(log)}));
    if (appState.investigation?.audit) main.append(el("button",{className:"btn",text:"返回原调用列表",onClick:()=>navigate("calls")}));
    if (["index","prepare","clone"].includes(task.kind) && (task.log || task.result?.log)) main.append(el("button",{className:"btn",text:"查看索引日志",onClick:()=>openOpLog(task.log || task.result.log)}));
    if (appState.me.user.code && task.status==="success" && ["index","prepare","clone"].includes(task.kind) && task.result?.name) {
      main.append(el("button",{className:"btn",text:"重建此索引",onClick:()=>{
        if (confirm("为 "+task.result.name+" 的提交 "+task.result.commit+" 重建索引？"))
          writeView("storage/index","POST",{name:task.result.name,commit:task.result.commit},t=>showTask(t.id));
      }}));
    }
    if (task.status === "failed") {
      if (task.kind === "gc") main.append(el("button",{className:"btn",text:"重新预览 GC",onClick:()=>navigate("gc")}));
      else if (task.kind === "clone" || task.kind === "prepare") main.append(el("button",{className:"btn",text:task.retry?.mode==="prepare" ? "继续准备工作树" : "重新填写任务",onClick:()=>{
        appState.investigation={mode:task.retry?.mode || task.kind,env:task.target.env,args:task.retry?.arguments || task.target};
        navigate("workbench");
      }}));
      else if (task.kind === "index") main.append(el("button",{className:"btn",text:"查看工作树",onClick:()=>navigate("storage")}));
      else main.append(el("button",{className:"btn",text:"重试任务",onClick:event=>{
        if (task.kind === "doctor" && !confirmDoctor(task.target)) return;
        if (!confirm("重新提交 "+task.kind+"？")) return;
        event.currentTarget.disabled = true;
        writeView(task.kind === "doctor" ? "doctor" : "repos/sync","POST",task.target,t=>showTask(t.id));
      }}));
    }
    if (["queued","running"].includes(task.status)) pollAfter(1200,loadTasks);
  });
  return loadView("/api/admin/tasks","读取任务失败：", data=>{
    const main = document.getElementById("main");
    const run = (text,path,opts) => el("button",{className:"btn",text,onClick:e=>{
      if (opts.fix && !confirm("执行诊断安全修复？")) return;
      e.currentTarget.disabled = true;
      writeView(path,"POST",opts,task=>showTask(task.id));
    }});
    main.replaceChildren(el("h1",{text:"后台任务与诊断"}),el("div",{className:"flex"},
      run("同步仓库","repos/sync",{}),
      el("button",{className:"btn",text:"刷新列表",onClick:loadTasks})),doctorControls(showTask));
    for (const t of data.items) main.append(el("button",{className:"btn",text:t.kind+" · "+labels[t.status]+" · "+t.actor+" · "+t.id,onClick:()=>showTask(t.id)}));
    if (!data.items.length) main.append(el("p",{text:"暂无任务"}));
  });
}
