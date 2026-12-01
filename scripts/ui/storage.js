import {showTask} from "./maintenance.js";
import {appState, loadView, navigate, pollAfter, registerReset, writeView} from "./console.js";
import {el, fmtBytes, toast} from "./dom.js";
import {openOpLog} from "./logs.js";

let filter = "all";
registerReset(() => { filter = "all"; });

function table(headers, rows) {
  return el("div",{className:"table-wrap"},el("table",null,
    el("thead",null,el("tr",null,headers.map(text=>el("th",{text})))),
    el("tbody",null,rows.map(cells=>el("tr",null,cells.map(cell=>el("td",null,cell)))))));
}

function removeTree(row, btn, onError) {
  if (!window.confirm("删除缓存目录 "+row.name+"（"+fmtBytes(row.size)+"）？")) return;
  btn.disabled = true;
  writeView("storage/worktree","DELETE",{name:row.name,version:row.version},result=>{
    toast(result.audit_warning || "已删除 "+row.name);
    loadStorage(true);
  }, {
    onError,
    onSettled:() => { btn.disabled = Boolean(row.protected || row.dirty); },
  });
}

export function loadStorage(force = false) {
  return loadView("/api/admin/storage"+(force ? "?refresh=1" : ""), "读取存储快照失败：", snap=>{
    render(snap);
    if (snap.refreshing) pollAfter(1000, loadStorage);
  });
}

function render(snap) {
  const main = document.getElementById("main");
  const errBox = el("div",{className:"card alert alert-error hidden"});
  const showErr = err => {
    errBox.replaceChildren(
      el("div",{text:"操作失败："+err.message}),
      el("div",null,el("button",{className:"btn",text:"刷新快照",onClick:()=>loadStorage(true)}))
    );
    errBox.className = "card alert alert-error stack";
  };
  const refresh = el("button",{className:"btn",text:"刷新快照",onClick:()=>loadStorage(true)});
  main.replaceChildren(el("div",{className:"row"},el("h1",{text:"磁盘与缓存"}),refresh,
    el("button",{className:"btn",text:"预览闲置清理",onClick:()=>navigate("gc")})),
    errBox,
    el("p",{text:[snap.collected_at, snap.refreshing ? "采集中" : "", snap.error].filter(Boolean).join(" · ")}));
  const data = snap.data;
  if (!data) return;
  const parts = Object.entries(data.partitions).map(([path,d])=>[path,fmtBytes(d.used),fmtBytes(d.free),fmtBytes(d.total)]);
  main.append(table(["磁盘路径","已用","可用","容量"],parts));
  const volume = el("section",{className:"card stack"},el("h2",{text:"目录占用"}));
  const total = Object.values(data.volumes).reduce((sum,n)=>sum+n,0);
  for (const [name,size] of Object.entries(data.volumes)) {
    volume.append(el("label",null,name+" · "+fmtBytes(size)+" ",el("progress",{max:total || 1,value:size})));
  }
  main.append(volume);
  for (const [category,items] of Object.entries(data.runtime)) {
    main.append(el("details",null,el("summary",{text:category+"（"+items.length+"）"}),
      el("pre",{className:"code-block",text:items.join("\n") || "无"})));
  }
  for (const error of data.errors) main.append(el("p",{text:error}));
  const filters = {all:"全部",expired:"超过闲置阈值",failed:"索引失败",residue:"残留目录",dirty:"有本地改动"};
  const selector = el("select",{"aria-label":"筛选缓存目录",onChange:e=>{filter=e.target.value;render(snap);}},
    Object.entries(filters).map(([value,text])=>el("option",{value,text,selected:value===filter})));
  const kinds = {branch:"分支",exact:"指定提交",residue:"残留"};
  const rows = data.worktrees.filter(r=>filter==="all" || r.state===filter || r[filter]===true).map(r=>{
    const actions = el("div",{className:"flex"});
    if (r.kind!=="residue") actions.append(el("button",{className:"link-btn",text:"索引日志",onClick:()=>openOpLog("index/"+r.name+".log")}));
    if (appState.me.user.code && r.kind !== "residue") actions.append(el("button",{className:"link-btn",text:"重建索引",onClick:e=>{
      if (!confirm("重建 "+r.name+" 的索引？")) return;
      const btn = e.currentTarget;
      btn.disabled = true;
      writeView("storage/index","POST",{name:r.name,version:r.version},t=>showTask(t.id),{
        onError:showErr,
        onSettled:()=>{ btn.disabled = false; },
      });
    }}));
    actions.append(el("button",{className:"link-btn",text:"删除",disabled:r.protected || r.dirty || snap.refreshing,onClick:e=>removeTree(r,e.currentTarget,showErr)}));
    return [r.name,kinds[r.kind],r.commit?.slice(0,12) || "—",r.state,fmtBytes(r.source_bytes),fmtBytes(r.index_bytes),
      r.idle_days.toFixed(1)+" / "+r.limit_days,r.protected ? "保护中" : "—",actions];
  });
  main.append(el("div",{className:"row"},el("h2",{text:"缓存工作树"}),selector),
    table(["名称","类型","提交","索引状态","源码","索引","闲置 / 阈值（天）","保护状态","操作"],rows),
    el("h2",{text:"主仓库"}),table(["仓库","占用","GitLab 路径","来源","最近 fetch"],
    data.repositories.map(r=>[r.name,fmtBytes(r.size),r.gitlab_path || "—",r.kind,r.fetched ? new Date(r.fetched*1000).toLocaleString() : "—"])));
}
