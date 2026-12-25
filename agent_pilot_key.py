"""Local admin-model credential management. No persistent override in the pilot."""
import http.client
import json
import os
from pathlib import Path
import re
from threading import Lock

API="/api/agent/key"
KEY=re.compile(r"sk-[A-Za-z0-9_-]{15,250}")
_lock=Lock()
_probe=Lock()
_mode="fallback"
_override=None
_verified=False
_version=0


def credential():
    with _lock:
        if _mode!="fallback":
            return _override
    try:
        p=Path.home()/".dsh/.credentials.yaml"
        if p.is_symlink() or not p.is_file() or p.stat().st_mode&0o077 or p.stat().st_uid!=os.geteuid() or p.stat().st_size>65536:
            return None
        match=re.search(r"""(?m)^  DEEPSEEK_API_KEY:[ \t]*['"]?(sk-[A-Za-z0-9_-]{15,250})['"]?[ \t]*$""",p.read_text())
        return match[1] if match else None
    except (OSError,UnicodeError):
        return None


def status():
    with _lock:
        mode,checked,override=_mode,_verified,_override
    enabled=bool(credential() if mode=="fallback" else override)
    return {"configured":enabled,"source":("本机已有凭据" if mode=="fallback" else "本次管理员配置") if enabled else "未启用",
            "verified":checked and enabled}


def probe(key):
    c=http.client.HTTPSConnection("api.deepseek.com",timeout=8)
    try:
        c.request("POST","/anthropic/v1/messages",json.dumps({"model":"deepseek-flash","max_tokens":24,
            "thinking":{"type":"disabled"},"messages":[{"role":"user","content":"Reply exactly: ERP-TEST-OK"}]}),
            {"x-api-key":key,"anthropic-version":"2023-06-01","Content-Type":"application/json"})
        r=c.getresponse()
        if r.status!=200:
            return False
        obj=json.loads(r.read(65536))
        return any("ERP-TEST-OK" in row.get("text","") for row in obj.get("content",[]))
    except (OSError,http.client.HTTPException,ValueError,TypeError,AttributeError):
        return False
    finally:
        c.close()


def request(environ,method):
    import server
    import agent_pilot
    global _mode,_override,_verified,_version
    err=server.ResponseError
    auth=agent_pilot.access(environ,method)
    if auth[0]["role"]!="admin" or auth[0]["ad_scoped"] or (not environ.get("hexu.real_agent") and os.getenv("ERP_AGENT_PILOT_LIVE")!="1"):
        raise err(403,"仅试点管理员能管理模型密钥")
    data=server.parse_json(environ,max_size=4096)
    action=data.get("action")
    if action not in ("status","save","test","remove") or set(data)!=({"action","key"} if action=="save" else {"action"}):
        raise err(400,"无效的密钥管理操作")
    if action in ("save","remove"):
        candidate=data.get("key")
        if action=="save" and (not isinstance(candidate,str) or not KEY.fullmatch(candidate)):
            raise err(400,"DeepSeek API Key 格式不正确")
        agent_pilot.access(environ,method,auth)
        with _lock:
            _mode="override" if action=="save" else "disabled"
            _override=candidate if action=="save" else None
            _verified=False
            _version+=1
    if action=="test":
        if not _probe.acquire(blocking=False):
            raise err(429,"已有密钥测试正在运行")
        try:
            with _lock:
                version=_version
            key=credential()
            if not key:
                raise err(400,"尚未配置可用密钥")
            if environ.get('hexu.real_agent'):
                from qa.jky_assistant import classify
                passed=classify(['订单','明细'],environ['hexu.real_agent'][1])=='orders'
            else:
                passed=probe(key)
            agent_pilot.access(environ,method,auth)
            with _lock:
                if version!=_version:
                    raise err(409,"密钥在测试期间已变更，请重新测试")
                _verified=passed
            if not passed:
                raise err(503,"官方接口验证未通过，请检查密钥权限、额度或网络")
        finally:
            _probe.release()
    return 200,server.json_bytes(status()),"application/json",[("Cache-Control","private, no-store")]
