"""控制台只读排障；工具名和参数均在本入口完成校验。"""
import json
import os
import time

import code_core as code
import diag
import elk_core as core
import mcp_server as mcp
from admin_members import RequestError

ELK = {"elk_envs","elk_ping","elk_indices","elk_fields","elk_search","elk_trace","elk_agg","elk_query_dsl"}
READ = ELK | {"code_repos","code_services","code_locate"}
LOCATE = {"env","host","service","repo","module","stack","context","max_snippets","confirm_production"}
SCHEMAS = {tool["name"]:tool["inputSchema"] for tool in mcp.TOOLS}
TYPES = {"string":str,"integer":int,"boolean":bool,"object":dict}


def validate(args, schema, keys=None):
    if not isinstance(args, dict):
        raise RequestError(400,"arguments 必须为对象")
    props = schema["properties"]
    if set(args) - (keys if keys is not None else props.keys()) or set(schema.get("required",[])) - args.keys():
        raise RequestError(400,"参数不在白名单中或缺少必填字段")
    for key,value in args.items():
        spec = props[key]
        if type(value) is not TYPES[spec["type"]] or ("enum" in spec and value not in spec["enum"]):
            raise RequestError(400,"参数类型或取值无效："+key)
        if key == "terms" and not all(isinstance(v,str) for v in value.values()):
            raise RequestError(400,"terms 仅支持字符串字段值")


def authorize(http, user, name, args):
    req, denied = http.restrict({"method":"tools/call","id":1,"params":{"name":name,"arguments":args}},user)
    if denied:
        raise RequestError(403,denied["result"]["content"][0]["text"])
    return req["params"]["arguments"]


def environment(user, args):
    env = core.get_env(core.load_config(),args.get("env"))
    if env.get("production") and not (args.get("env") and user["prod"] and args.get("confirm_production") is True):
        raise RequestError(403,"生产操作需要 prod 权限、明确环境及再次确认")
    return env


def local_target(cfg,args):
    if not any(os.path.isdir(root) for root in cfg["roots"]):
        raise RequestError(409,"本地代码目录未就绪")
    if args.get("repo") and args["repo"] not in code.repo_map(cfg):
        raise RequestError(409,"本地仓库未就绪，请先同步或准备仓库")
    module = args.get("module","")
    if os.path.isabs(module) or ".." in module.replace("\\","/").split("/"):
        raise RequestError(400,"模块必须是仓库内相对路径")


def log_results(name,args,env):
    p = dict(args)
    if name == "elk_trace":
        p["trace"] = p["trace_id"]
        p.setdefault("since","7d")
        p.setdefault("size",500)
    tz = core.parse_tz(p.get("tz"))
    result = core.search_result(env,p,tz,interactive=False)
    env = result["env"]
    env = dict(env,mask=True) if env.get("production") else env
    fields = env["_fields"]
    rows = []
    for hit in result["hits"]:
        source = hit.get("_source",{})
        row = {key:core.mask(env,str(core.dig(source,fields[key]) or ""))
               for key in ("time","timestamp","level","trace","host","message","stack")}
        if not row["stack"] and code.parse_stack(row["message"]):
            row["stack"] = row["message"]
        if p.get("json"):
            row["source"] = core.mask(env,json.dumps(source,ensure_ascii=False,indent=2))
        columns = [k.strip() for k in p.get("columns","").split(",") if k.strip()]
        if columns:
            row["columns"] = {k:core.mask(env,str(core.dig(source,fields.get(k,k)) or "")) for k in columns}
        rows.append(row)
    notes = list(result["notes"])
    if name == "elk_trace" and p.get("related") != "off" and not p.get("index") and not p.get("json"):
        notes.extend(core.follow_related(env,result["hits"],p,tz,False))
    return {"rows":rows,"total":result["total"],"index":result["index"],"took":result["took"],
            "notes":[core.mask(env,n) for n in notes]}


def invoke(http,user,data):
    if set(data) - {"name", "arguments"}:
        raise RequestError(400,"工具请求仅接受 name 和 arguments")
    name, args = data.get("name"), data.get("arguments",{})
    if not isinstance(name,str) or name not in READ:
        raise RequestError(400,"只读入口不支持此工具")
    validate(args,SCHEMAS[name],LOCATE if name=="code_locate" else None)
    if args.get("sync"):
        raise RequestError(400,"仓库同步请使用后台任务入口")
    start = time.monotonic()
    success = permitted = False
    error = None
    error_cat = None
    del core.heal_events()[:]
    try:
        args = authorize(http,user,name,args)
        if name == "elk_envs":
            cfg = core.load_config()
            result = {"environments":[{"name":k,"aliases":v.get("aliases",[]),"production":bool(v.get("production"))}
                                     for k,v in cfg["environments"].items()], "default":cfg.get("default_env"),
                      "text":core.describe_envs(cfg,args.get("verbose",False))}
        elif name == "code_repos":
            result = {"text":mcp.handle_tool(name,args)}
        else:
            if name == "code_services":
                env = core.get_env(core.load_config(), args["env"]) if args.get("env") else None
            else:
                env = environment(user, args)
            permitted = True
            if env and env.get("production"):
                env = dict(env,mask=True)
            if name in ("elk_trace","elk_search"):
                result = log_results(name,args,env)
            elif name == "elk_agg":
                p = dict(args, tz=args.get("tz") or "+08:00")
                result = core.op_agg(env,p,core.parse_tz(p["tz"]),interactive=False,structured=True)
            elif name == "elk_fields":
                text = core.op_fields(env,args.get("index"),args.get("grep"),interactive=False)
                result = {"fields":[line.rsplit(None,1) for line in text.splitlines() if line.strip()]}
            elif name == "elk_indices":
                pattern = core.resolve_named(env,args.get("pattern"),False)
                rows = core.call(env,"GET","/_cat/indices/%s?format=json&h=index,docs.count,store.size,health&s=index:desc" % pattern,interactive=False)
                result = {"indices":[{"name":core.mask(env,r["index"]), "docs":r.get("docs.count"),
                                      "size":r.get("store.size"),"health":r.get("health")}
                                     for r in (rows or [])[:args.get("limit",50)]]}
            elif name == "code_locate":
                cfg = code.load_code_config()
                local_target(cfg,args)
                result = code.op_locate(cfg,env,args,core.parse_tz(None),True,structured=True)
                result["text"] = core.mask(env,result["text"])
            elif name == "code_services":
                result = {"text":code.op_services(code.load_code_config(),args,env)}
            else:
                result = {"text":core.mask(env,mcp.handle_tool(name,args))}
        success = True
        return result
    except RequestError as exc:
        error = str(exc)
        raise
    except core.ElkError as exc:
        message = str(exc).splitlines()[0] if str(exc) else "工具执行失败"
        # 上游异常可能回显查询。审计只存分类，不持久化原始请求或堆栈。
        error_cat = diag.classify(message)[0]
        error = error_cat
        raise RequestError(400 if not getattr(exc,"status",None) else 502, diag._mask_text(message)[:300]) from exc
    finally:
        diag.log_call(name,args,success,int((time.monotonic()-start)*1000),
                      err=None if success else (error or "控制台查询失败"),user=user["name"],
                      healed=list(core.heal_events()),include_refs=permitted or success,
                      cat=None if success else error_cat)
