"""Real local DSH process against a deterministic loopback model and MCP server.
The adapter accepts no provider URL, credentials, paths or tool names from a browser.
"""
import json
from contextvars import ContextVar
import os
from pathlib import Path
import re
import subprocess
import tempfile
import threading
import http.client
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlsplit

from agent_pilot import TOOLS, SOURCE_TOOLS

ERP_VIEW_TOOL = "authorize_read_view"
MODEL_ID = "deepseek-flash"
MODEL_VERSION = "DeepSeek-V4.1-Flash-1214"
ERP_VIEWS = frozenset(("orders", "stock", "shipping", "cost", "summary", "ads_daily", "pricing_preview", "invoice_preview",
                       "invoice_review", "quote_review", "refund_review", "auto_review", "my_exceptions"))
CATALOG={**TOOLS,**SOURCE_TOOLS,ERP_VIEW_TOOL:("确认指定的只读查询类型；数据由 ERP 执行并且不传给模型","view")}

DSH = Path("/Applications/DeepSeek Harness.app/Contents/Resources/runtime/cli/bin/dsh")
VERSION = "0.3.0-rc.5"
PREFIX = "mcp__erp__"
DENY = ("tool-", "web-", "agent-team", "subagent", "ptc-runtime", "workflow-ptc",
        "llm-deepseek-account", "llm-pi-ai", "session-telemetry-otel", "session-title-llm", "mcp-resources", "plugin-package-inventory-deepseek")
_slots = threading.BoundedSemaphore(2)
account = ContextVar("agent_account",default=None)


def patch_tree(default, port):
    ids = re.findall(r"^- id: ([a-z0-9-]+)$",default,re.M)
    if not {"tool-bash","tool-fs","session-log-deepseek","llm-deepseek"} <= set(ids):
        raise RuntimeError("unexpected default profile")
    rows = [f"- id: {k}\n  disabled: true" for k in ids if k.startswith(DENY) and k != "tool-registry-native"]
    rows.append("- id: session-log-deepseek\n  disabled: true")
    rows.append(f"""- insert:
  - id: mcp-erp-pilot
    name: '@deepseek-ai/dsh-mcp-client'
    config:
      serverName: erp
      transport: streamable-http
      url: http://127.0.0.1:{port}/mcp
      startupTimeoutMs: 3000
      toolCallTimeoutMs: 26000
      failOnStartupError: true""")
    return "\n".join(rows)+"\n"


def tool_schema(name):
    description,arg = CATALOG[name]
    return {"name":name,"description":description,"inputSchema":{"type":"object",
             "properties":{arg:{"type":"string"}},"required":[arg],"additionalProperties":False},
             "annotations":{"readOnlyHint":True,"destructiveHint":False,"openWorldHint":False}}


def handler(permitted, query, build, seen, authorize, live_key=None, proxy="",uid=None):
    name, value = query
    expected = {PREFIX+k for k in permitted}
    actual_args = {CATALOG[name][1]:value}

    class Loopback(BaseHTTPRequestHandler):
        def log_message(self,*_):
            pass

        def send(self,status,data,media="application/json"):
            body = data if isinstance(data,bytes) else json.dumps(data,ensure_ascii=False).encode()
            self.send_response(status)
            self.send_header("Content-Type",media)
            self.send_header("Content-Length",str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def _mcp(self,p):
            op = p.get("method")
            rid = p.get("id")
            if "id" not in p:
                return self.send(202,b"")
            if op=="initialize":
                offered = (p.get("params") or {}).get("protocolVersion")
                result={"protocolVersion":offered if offered in ("2025-06-18","2025-11-25") else "2025-11-25",
                        "serverInfo":{"name":"hexu-synthetic","version":"1"},"capabilities":{"tools":{}}}
            elif op=="tools/list":
                result={"tools":[tool_schema(k) for k in sorted(permitted)]}
            elif op=="tools/call":
                args=p.get("params") or {}
                try:
                    authorize()
                    ok = args.get("name")==name and args.get("arguments")==actual_args and value in permitted.get(name,[])
                except Exception:
                    ok = False
                if ok and not seen["tool"]:
                    seen["tool"]+=1
                    try:
                        seen["result"]=build()
                        authorize()
                    except Exception:
                        ok=False
                else:
                    ok=False
                text=("ERP 已执行核验，结果由 ERP 页面直接显示。" if live_key else json.dumps(seen.get("result"),ensure_ascii=False)) if ok else "未获得此数据授权"
                result={"content":[{"type":"text","text":text}],"isError":not ok}
            else:
                return self.send(200,{"jsonrpc":"2.0","id":rid,"error":{"code":-32601,"message":"Unknown method"}})
            return self.send(200,{"jsonrpc":"2.0","id":rid,"result":result})

        def _model(self,p):
            names=[x.get("name") for x in p.get("tools",[])]
            if set(names)!=expected or len(names)!=len(expected) or any(k.startswith("dsh_") for k in p):
                seen["rejected"]=True
                return self.send(400,{"error":{"message":"unsafe harness configuration"}})
            seen["model"]+=1
            if seen["model"]>3:
                return self.send(400,{"error":{"message":"trial turn limit"}})
            results=[b for m in p.get("messages",[]) for b in (m.get("content") if isinstance(m.get("content"),list) else [])
                     if isinstance(b,dict) and b.get("type")=="tool_result"]
            if live_key:
                return self._forward(p,results)
            if not results and not seen["tool"]:
                block={"type":"tool_use","id":"toolu_hexu_fixture","name":PREFIX+name,"input":{}}
                delta={"type":"input_json_delta","partial_json":json.dumps(actual_args,ensure_ascii=False)}
                reason="tool_use"
            elif seen["tool"]==1 and len(results)==1:
                block={"type":"text","text":""}
                delta={"type":"text_delta","text":"已查询演示数据。"}
                reason="end_turn"
            else:
                seen["rejected"]=True
                return self.send(400,{"error":{"message":"unexpected tool sequence"}})
            events=[
                ("message_start",{"message":{"id":"msg_hexu","type":"message","role":"assistant",
                    "content":[],"model":p.get("model","deepseek-flash"),"stop_reason":None,
                    "stop_sequence":None,"usage":{"input_tokens":1,"output_tokens":0}}}),
                ("content_block_start",{"index":0,"content_block":block}),
                ("content_block_delta",{"index":0,"delta":delta}),
                ("content_block_stop",{"index":0}),
                ("message_delta",{"delta":{"stop_reason":reason,"stop_sequence":None},"usage":{"output_tokens":1}}),
                ("message_stop",{}),
            ]
            response=b"".join(("event: "+kind+"\ndata: "+json.dumps({"type":kind,**data},ensure_ascii=False)+"\n\n").encode()
                              for kind,data in events)
            self.send(200,response,"text/event-stream")

        def _forward(self,p,results):
            # Rebuild the official upstream request instead of relaying the
            # runtime's raw history. No original employee prompt, business
            # fields, local paths, credentials, or optional event logs enter it.
            tool=PREFIX+name
            first={"role":"user","content":"调用指定的 ERP 只读测试工具，然后简短确认操作完成。"}
            schema={"name":tool,"description":CATALOG[name][0],
                    "input_schema":tool_schema(name)["inputSchema"]}
            body={"model":MODEL_ID,"stream":True,"max_tokens":128,
                  "thinking":{"type":"disabled"},"messages":[first],"tools":[schema],
                  "system":"Use only the specified read-only ERP tool. ERP business data are not provided in this conversation." if name==ERP_VIEW_TOOL else "This is a synthetic ERP acceptance test. Use only the specified read tool."}
            if seen["model"]==1 and not results and not seen["tool"]:
                body["messages"][0]["content"]+=f" 参数：{json.dumps(actual_args,ensure_ascii=False)}"
                body["tool_choice"]={"type":"tool","name":tool}
            elif seen["model"]==2 and seen["tool"]==1 and len(results)==1:
                call_id=results[0].get("tool_use_id","")
                if not isinstance(call_id,str) or not re.fullmatch(r"[A-Za-z0-9_-]{1,150}",call_id):
                    return self.send(400,{"error":{"message":"invalid tool receipt"}})
                body["messages"].extend([
                    {"role":"assistant","content":[{"type":"tool_use","id":call_id,"name":tool,"input":actual_args}]},
                    {"role":"user","content":[{"type":"tool_result","tool_use_id":call_id,
                        "content":"ERP 已处理只读核验。真实响应仅在 ERP 页面显示。"}]},
                ])
                body["tool_choice"]={"type":"none"}
            else:
                seen["rejected"]=True
                return self.send(400,{"error":{"message":"unexpected live turn sequence"}})
            # Abort if a future connector accidentally places anything except
            # our known synthetic key into the external request.
            allowed_value=value in ERP_VIEWS if name==ERP_VIEW_TOOL else value in {"DEMO-SKU","DEMO-1001","演示品牌A","演示品牌B","verify"}
            if not allowed_value:
                return self.send(400,{"error":{"message":"non-synthetic value blocked"}})
            target="api.deepseek.com"
            p=urlsplit(proxy)
            if p.scheme=="http" and p.hostname in ("localhost","127.0.0.1") and p.port:
                conn=http.client.HTTPSConnection(p.hostname,p.port,timeout=9)
                conn.set_tunnel(target,443)
            else:
                conn=http.client.HTTPSConnection(target,timeout=9)
            try:
                import ai_usage
                with ai_usage.agent_request(uid,'harness',MODEL_ID) as record:
                    conn.request("POST","/anthropic/v1/messages",json.dumps(body,ensure_ascii=False).encode(),
                                 {"Content-Type":"application/json","x-api-key":live_key,
                                  "anthropic-version":"2023-06-01","Accept":"text/event-stream"})
                    result=conn.getresponse()
                    out=result.read(250_001)
                    if result.status!=200 or len(out)>250_000 or "text/event-stream" not in (result.getheader("Content-Type") or ""):
                        seen["rejected"]=True
                        return self.send(502,{"error":{"message":"Official test provider did not complete"}})
                    record(ai_usage.stream_usage(out))
                return self.send(200,out,"text/event-stream")
            except (OSError,ValueError):
                seen["rejected"]=True
                return self.send(502,{"error":{"message":"Official test provider unavailable"}})
            finally:
                conn.close()

        def do_POST(self):
            size = int(self.headers.get("Content-Length") or 0)
            if not 0 < size < 1_000_000:
                return self.send(400,{})
            try:
                p=json.loads(self.rfile.read(size))
                if not isinstance(p,dict):
                    raise ValueError
            except ValueError:
                return self.send(400,{})
            if self.path=="/mcp":
                return self._mcp(p)
            if self.path in ("/messages","/v1/messages","/anthropic/v1/messages","/v1/v1/messages"):
                return self._model(p)
            self.send(404,{})

        def do_GET(self):
            self.send(405,{})

    return Loopback


def run(permitted, query, build, authorize, *, live=False, proxy=""):
    if not _slots.acquire(blocking=False):
        raise RuntimeError("busy")
    try:
        return _run(permitted,query,build,authorize,live,proxy)
    except subprocess.SubprocessError as exc:
        raise RuntimeError("harness failed") from exc
    finally:
        _slots.release()


def _run(permitted, query, build, authorize, live=False, proxy=""):
    if not DSH.is_file():
        raise RuntimeError("local harness unavailable")
    seen={"tool":0,"model":0,"rejected":False}
    live_key=None
    if live or os.environ.get("ERP_AGENT_PILOT_LIVE")=="1":
        from agent_pilot_key import credential
        live_key=credential()
        if not live_key:
            raise RuntimeError("missing or disabled local model credential")
    with tempfile.TemporaryDirectory(prefix="hexu-agent-") as d, \
            ThreadingHTTPServer(("127.0.0.1",0),handler(permitted,query,build,seen,authorize,live_key,proxy,account.get())) as http:
        root=Path(d)
        (root/"workspace").mkdir()
        (root/"home").mkdir()
        (root/"config").mkdir()
        port=http.server_port
        # Never inherit the owner's credential, proxies, configured provider or DSH home.
        env={"PATH":"/usr/bin:/bin","HOME":str(root/"home"),"DSH_HOME":str(root/"config"),
             "DEEPSEEK_API_KEY":"synthetic-not-a-key","DEEPSEEK_BASE_URL":f"http://127.0.0.1:{port}/v1",
             "NO_PROXY":"127.0.0.1,localhost","HTTP_PROXY":"http://127.0.0.1:1",
             "HTTPS_PROXY":"http://127.0.0.1:1","ALL_PROXY":"http://127.0.0.1:1",
             "LANG":"en_US.UTF-8","DSH_SYSTEM_PROMPT":"Use exactly the selected read-only fixture tool."}
        opts=dict(cwd=root/"workspace",env=env,capture_output=True,text=True,timeout=5,check=True)
        version=subprocess.run([str(DSH),"--version"],**opts).stdout.strip()
        if version not in (VERSION,"v"+VERSION):
            raise RuntimeError("unknown harness version")
        default=subprocess.run([str(DSH),"headless","--dump-default-config"],**opts).stdout
        patch=root/"safe.yml"
        patch.write_text(patch_tree(default,port))
        thread=threading.Thread(target=http.serve_forever,daemon=True)
        thread.start()
        try:
            opts["timeout"]=41 if live_key else 16
            subprocess.run([str(DSH),"headless","--patch",str(patch),"--approval-policy","never","-"],
                           input="执行这次模拟查询并完成。",**opts)
        finally:
            http.shutdown()
            thread.join()
        if not (seen["tool"]==1 and seen["model"]==2 and not seen["rejected"] and isinstance(seen.get("result"),dict)):
            raise RuntimeError("harness handshake or model envelope not verified")
    return seen["result"]
