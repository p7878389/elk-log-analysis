import {appState, loadView, writeView} from "./console.js";
import {el} from "./dom.js";

const flags = {admin:"管理员", prod:"生产查询", code:"查看源码", disabled:"停用"};

function permissionFields(values) {
  const inputs = Object.fromEntries(Object.keys(flags).map(key =>
    [key, el("input", {type:"checkbox", checked:values[key]})]));
  return {
    controls:Object.entries(inputs).map(([key,input]) => el("label", null, input, flags[key])),
    values:() => Object.fromEntries(Object.entries(inputs).map(([key,input]) => [key,input.checked]))
  };
}

function memberAction(name, method, data, button) {
  button.disabled = true;
  writeView("tokens" + (method === "POST" ? "" : "/" + encodeURIComponent(name)), method, data, result => {
    if (!result.token && !result.snippet) return loadMembers();
    const panel = el("section",{className:"card stack"},el("h2",{text:result.applied ? "成员凭据已更新" : "只读模式：手动应用配置"}));
    function copy(label, value) {
      const area = el("textarea",{readOnly:true,rows:3,value});
      panel.append(el("label",null,label,area),el("button",{className:"btn",text:"复制"+label,onClick:async () => {
        area.select();
        if (navigator.clipboard) await navigator.clipboard.writeText(value);
        else document.execCommand("copy");
      }}));
    }
    if (result.snippet) copy("成员配置",JSON.stringify(result.snippet,null,2));
    if (result.token) {
      copy("一次性 Token（请保存为 ELK_MCP_TOKEN）",result.token);
      for (const [client, config] of Object.entries(result.clients)) copy(client, config);
    }
    panel.append(el("button",{className:"btn",text:"完成",onClick:loadMembers}));
    document.getElementById("main").replaceChildren(panel);
  });
}

export function loadMembers() {
  return loadView("/api/admin/tokens","加载成员失败：", data => {
    const main = document.getElementById("main");
    const name = el("input",{placeholder:"成员名",required:true});
    const perms = permissionFields({code:true});
    const submit = el("button",{className:"btn",text:"新增成员",type:"submit"});
    const form = el("form",{className:"card stack",onSubmit:event => {
      event.preventDefault();
      memberAction(name.value,"POST",{name:name.value,...perms.values()},submit);
    }},el("h2",{text:"新增成员"}),name,el("div",{className:"flex"},perms.controls),submit);
    main.replaceChildren(el("h1",{text:"成员 Token"}),form);
    if (!appState.me.tokens_storage?.writable) main.append(el("p",{text:"配置只读；新增或修改时可生成配置片段。"}));
    main.append(el("p",{text:"近 7 天调用 · "+data.coverage.label}));
    for (const m of data.items) {
      const fields = permissionFields(m);
      const card = el("section",{className:"card stack"},el("h2",{text:m.name}),
        el("div",{text:m.source+" · 指纹 "+m.fingerprint+" · "+m.calls+" 次调用 · 最近 "+(m.last_seen || "无记录")}));
      if (m.source === "file") {
        const action = (text,method,body,confirmFirst) => el("button",{className:"btn",text,onClick:e => {
          if (!confirmFirst || window.confirm(text+"成员 "+m.name+"？")) memberAction(m.name,method,{...body(),version:m.version},e.currentTarget);
        }});
        card.append(el("div",{className:"flex"},fields.controls),el("div",{className:"flex"},
          action("保存权限","PATCH",fields.values,false),action("轮换","PATCH",()=>({rotate:true}),true),
          action("删除","DELETE",()=>({}),true)));
      } else {
        card.append(el("p",{text:"配置来源只读，可生成片段后手动更新。"}),el("div",{className:"flex"},fields.controls),
          el("button",{className:"btn",text:"生成权限片段",onClick:e=>{
            memberAction(m.name,"PATCH",{...fields.values(),snippet_only:true,version:m.version},e.currentTarget);
          }}));
      }
      main.append(card);
    }
  });
}
