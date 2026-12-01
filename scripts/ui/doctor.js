import {appState, writeView} from "./console.js";
import {el, pill} from "./dom.js";

export function confirmDoctor(options) {
  if (options.confirm_production && !confirm("确认探测生产环境的连通性与服务映射？")) return false;
  return !options.fix || confirm("执行诊断，并对缓存与运行时状态应用安全修复？");
}

export function doctorControls(showTask, onError) {
  const connectivity = el("input",{type:"checkbox",checked:true});
  const production = el("input",{type:"checkbox",disabled:!appState.me.user.prod});
  connectivity.addEventListener("change",()=>{
    production.disabled = !connectivity.checked || !appState.me.user.prod;
    if (production.disabled) production.checked = false;
  });
  const days = el("select",{"aria-label":"诊断日志窗口"},[1,7,30].map(n=>el("option",{value:n,text:n+" 天",selected:n===7})));
  const start = (text,fix) => el("button",{className:"btn",text,onClick:e=>{
    const options = {connectivity:connectivity.checked,confirm_production:production.checked,days:Number(days.value),fix};
    if (!confirmDoctor(options)) return;
    const btn = e.currentTarget;
    btn.disabled = true;
    writeView("doctor","POST",options,task=>showTask(task.id),{
      onError,
      onSettled:()=>{ btn.disabled = false; },
    });
  }});
  return el("section",{className:"card stack"},el("h2",{text:"系统诊断"}),
    el("div",{className:"flex"},el("label",null,connectivity,"检查 ELK 连通性与服务映射"),
      el("label",null,production,"包含生产环境"),el("label",null,"日志窗口 ",days)),
    el("div",{className:"flex"},start("运行诊断",false),start("诊断并修复",true)));
}

export function doctorReport(result) {
  const rows = result.rows || [];
  const panel = el("section",{className:"card stack"},el("h2",{text:"诊断报告"}));
  const levels = {FAIL:"error",WARN:"warning",FIXED:"primary",OK:"success"};
  const counts = Object.keys(levels).map(level=>pill(level+" "+rows.filter(r=>r.level===level).length,levels[level]));
  panel.append(el("div",{className:"flex"},counts,
    result.elapsed_ms != null ? el("span",{text:"用时 "+(result.elapsed_ms/1000).toFixed(2)+" 秒"}) : null));
  for (const row of rows) {
    if (row.level === "SEC") panel.append(el("h3",{text:row.message}));
    else panel.append(el("div",null,pill(row.level,levels[row.level] || "muted")," "+row.message,
      row.action ? el("p",{className:"muted",text:row.action}) : null));
  }
  return panel;
}
