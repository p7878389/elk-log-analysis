import {appState, loadView, navigate, pollAfter, registerReset, writeView} from "./console.js";
import {confirmDoctor, doctorControls, doctorReport} from "./doctor.js";
import {openOpLog} from "./logs.js";
import {el, fmtBytes} from "./dom.js";

function inlineErrorBox() {
  return el("div", {className: "card alert alert-error hidden"});
}

function showInlineError(box, msg) {
  box.textContent = msg;
  box.classList.remove("hidden");
}

function hideInlineError(box) {
  box.textContent = "";
  box.classList.add("hidden");
}

export function loadGc() {
  const main = document.getElementById("main");
  const errBox = inlineErrorBox();
  const selections = el("div",{className:"card stack hidden"});
  const field = () => el("input",{type:"number",min:0,step:"any",placeholder:"使用服务端配置"});
  const days = field(), exact = field();
  const invalidate = () => {
    selections.replaceChildren();
    selections.classList.add("hidden");
  };
  for (const input of [days,exact]) input.addEventListener("input",invalidate);
  const previewBtn = el("button",{className:"btn",text:"预览候选",onClick:()=>preview()});
  function preview() {
    hideInlineError(errBox);
    invalidate();
    const data = {dry_run:true};
    if (days.value !== "") {
      const n = Number(days.value);
      if (!Number.isFinite(n) || n < 0) { showInlineError(errBox, "操作失败：分支闲置天数须为非负数"); return; }
      data.days = n;
    }
    if (exact.value !== "") {
      const n = Number(exact.value);
      if (!Number.isFinite(n) || n < 0) { showInlineError(errBox, "操作失败：精确提交闲置天数须为非负数"); return; }
      data.exact_days = n;
    }
    const requested = [days.value,exact.value].join("/");
    previewBtn.disabled = true;
    selections.classList.remove("hidden");
    selections.replaceChildren(el("div",{className:"muted small",text:"正在计算候选目录..."}));
    writeView("storage/gc","POST",data, snap => {
      if (requested !== [days.value,exact.value].join("/")) return;
      selections.replaceChildren();
      const choices = snap.items.map(item => {
        const box = el("input",{type:"checkbox",checked:true,value:item.name});
        selections.append(el("label",null,box,item.name+" · "+fmtBytes(item.bytes)));
        return box;
      });
      if (!choices.length) selections.append(el("p",{text:"没有符合阈值的缓存目录"}));
      else selections.append(el("button",{className:"btn",text:"执行确认的清理",onClick:e => {
        hideInlineError(errBox);
        const names = choices.filter(box=>box.checked).map(box=>box.value);
        if (!names.length) { showInlineError(errBox, "请至少勾选一项要清理的缓存目录"); return; }
        const bytes = snap.items.filter(i=>names.includes(i.name)).reduce((n,i)=>n+i.bytes,0);
        if (!confirm("清理 "+names.length+" 项，预计 "+fmtBytes(bytes)+"？\n"+names.join("\n"))) return;
        const btn = e.currentTarget;
        btn.disabled = true;
        writeView("storage/gc","POST",{preview_id:snap.preview_id,names},task=>showTask(task.id),{
          onError:err=>showInlineError(errBox,"操作失败："+err.message),
          onSettled:()=>{ btn.disabled = false; },
        });
      }}));
    }, {
      onError:err => {
        invalidate();
        showInlineError(errBox,"操作失败："+err.message);
      },
      onSettled:() => { previewBtn.disabled = false; },
    });
  }
  main.replaceChildren(el("h1",{text:"闲置缓存清理"}),errBox,el("div",{className:"card stack"},
    el("label",null,"分支闲置天数 ",days),el("label",null,"精确提交闲置天数 ",exact),
    previewBtn),selections);
}

const labels = {queued:"排队", running:"运行中", success:"成功", failed:"失败"};
let selected = null;
export function resetSelectedTask() {
  selected = null;
}
registerReset(resetSelectedTask);

export function showTask(id) {
  selected = id;
  navigate("tasks");
}
export function loadTasks() {
  if (selected) return loadView("/api/admin/tasks/"+encodeURIComponent(selected),"读取任务失败：",task=>{
    const main = document.getElementById("main");
    const errBox = inlineErrorBox();
    const showErr = err => showInlineError(errBox, "操作失败：" + err.message);
    main.replaceChildren(el("h1",{text:"任务 "+task.id}),errBox,el("p",{text:task.kind+" · "+(labels[task.status] || task.status)+" · "+task.actor}),
      el("div",{text:"操作参数："+JSON.stringify(task.target)}),
      el("pre",{className:"card code-block",text:[task.audit_warning,task.error,task.kind !== "doctor" && task.result && JSON.stringify(task.result,null,2)].filter(Boolean).join("\n")}),
      el("button",{className:"btn",text:"全部任务",onClick:()=>{selected=null;loadTasks();}}));
    if (task.kind === "doctor" && task.result) main.append(doctorReport(task.result));
    main.append(el("button",{className:"btn",text:"查看任务审计",onClick:()=>{
      appState.auditFilter.task_id = task.id;
      appState.auditFilter.page = 1;
      navigate("audit");
    }}));
    const log = {gc:"gc.log",repo_sync:"sync.log"}[task.kind];
    if (log) main.append(el("button",{className:"btn",text:"查看 "+log,onClick:()=>openOpLog(log)}));
    if (appState.investigation?.audit) main.append(el("button",{className:"btn",text:"返回原调用列表",onClick:()=>{
      appState.investigation.audit = false;
      navigate("calls");
    }}));
    if (["index","prepare","clone"].includes(task.kind) && (task.log || task.result?.log)) main.append(el("button",{className:"btn",text:"查看索引日志",onClick:()=>openOpLog(task.log || task.result.log)}));
    if (appState.me.user.code && task.status==="success" && ["index","prepare","clone"].includes(task.kind) && task.result?.name) {
      main.append(el("button",{className:"btn",text:"重建此索引",onClick:e=>{
        if (!confirm("为 "+task.result.name+" 的提交 "+task.result.commit+" 重建索引？")) return;
        hideInlineError(errBox);
        const btn = e.currentTarget;
        btn.disabled = true;
        writeView("storage/index","POST",{name:task.result.name,commit:task.result.commit},t=>showTask(t.id),{
          onError:showErr,
          onSettled:()=>{ btn.disabled = false; },
        });
      }}));
    }
    if (task.status === "failed") {
      if (task.kind === "gc") main.append(el("button",{className:"btn",text:"重新预览 GC",onClick:()=>navigate("gc")}));
      else if (task.kind === "clone" || task.kind === "prepare") {
        if (appState.me.user.code) main.append(el("button",{className:"btn",text:task.retry?.mode==="prepare" ? "继续准备工作树" : "重新填写任务",onClick:()=>{
          appState.investigation={mode:task.retry?.mode || task.kind,env:task.target.env,args:task.retry?.arguments || task.target};
          navigate("workbench");
        }}));
      }
      else if (task.kind === "index") main.append(el("button",{className:"btn",text:"查看工作树",onClick:()=>navigate("storage")}));
      else main.append(el("button",{className:"btn",text:"重试任务",onClick:event=>{
        if (task.kind === "doctor" && !confirmDoctor(task.target)) return;
        if (!confirm("重新提交 "+task.kind+"？")) return;
        hideInlineError(errBox);
        const btn = event.currentTarget;
        btn.disabled = true;
        writeView(task.kind === "doctor" ? "doctor" : "repos/sync","POST",task.target,t=>showTask(t.id),{
          onError:showErr,
          onSettled:()=>{ btn.disabled = false; },
        });
      }}));
    }
    if (["queued","running"].includes(task.status)) pollAfter(1200,loadTasks);
  }, null, null, error => {
    selected = null;
    document.getElementById("main").replaceChildren(
      el("div",{className:"card alert alert-error stack"},
        el("div",{text:"读取任务失败："+error.message}),
        el("div",null,el("button",{className:"btn",text:"全部任务",onClick:()=>loadTasks()}))
      )
    );
  });
  return loadView("/api/admin/tasks","读取任务失败：", data=>{
    const main = document.getElementById("main");
    const errBox = inlineErrorBox();
    const showErr = err => showInlineError(errBox, "操作失败：" + err.message);
    const run = (text,path,opts) => el("button",{className:"btn",text,onClick:e=>{
      if (opts.fix && !confirm("执行诊断安全修复？")) return;
      hideInlineError(errBox);
      const btn = e.currentTarget;
      btn.disabled = true;
      writeView(path,"POST",opts,task=>showTask(task.id),{
        onError:showErr,
        onSettled:()=>{ btn.disabled = false; },
      });
    }});
    main.replaceChildren(el("h1",{text:"后台任务与诊断"}),errBox,el("div",{className:"flex"},
      run("同步仓库","repos/sync",{}),
      el("button",{className:"btn",text:"刷新列表",onClick:()=>loadTasks()})),doctorControls(showTask,showErr));
    for (const t of data.items) main.append(el("button",{className:"btn",text:t.kind+" · "+(labels[t.status] || t.status)+" · "+t.actor+" · "+t.id,onClick:()=>showTask(t.id)}));
    if (!data.items.length) main.append(el("p",{text:"暂无任务"}));
  });
}
