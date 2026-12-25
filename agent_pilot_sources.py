"""Two fixed, admin-only local source probes; no writes and no raw output to the model."""
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile

ROOT=Path(__file__).resolve().parent/"data/jky-private"
LABELS={"jky_snapshot":"吉客云 · 本地快照","jky_check":"吉客云 CLI · 销售单核验","qianchuan_check":"千川 MCP · 日耗工具核验"}


def card(tool,status,note):
    return dict(title=LABELS[tool],columns=["连接状态","核验结果"],rows=[[status,note]],kind="source")


def existing_jky_keychain():
    if sys.platform!="darwin":
        return None
    try:
        p=subprocess.run(["/usr/bin/security","find-generic-password","-s","com.hexu.erp.jackyun.readonly",
                          "-a","Test erp","-w"],capture_output=True,stdin=subprocess.DEVNULL,timeout=12)
    except (OSError,subprocess.SubprocessError):
        return None
    if p.returncode or not 1<=len(p.stdout)<=2048:
        return None
    try:
        item=json.loads(p.stdout)
    except (ValueError,UnicodeError):
        return None
    if not isinstance(item,dict) or set(item)!={"app_key","app_secret"} or not all(
            isinstance(val,str) and re.fullmatch(r"[!-~]{5,256}",val) and "*" not in val for val in item.values()):
        return None
    # Keychain credential goes only to the signed read-only CLI subprocess
    # using the repo's existing documented CLI variables, never argv or logs.
    return item


def jackyun():
    sample=ROOT/"order_sample.json"
    cli=ROOT/"bin/jky-cli"
    if not cli.is_file() or not sample.is_file() or sample.is_symlink() or sample.stat().st_size>250_000:
        return card("jky_check","未就绪","需要官方 CLI 和本机已选验收订单。")
    entries=json.loads(sample.read_text())["rows"]
    order=entries[0]["order_no"]
    if not re.fullmatch(r"[A-Za-z0-9_.-]{1,80}",order):
        return card("jky_check","未就绪","本地验收订单编号不符合格式。")
    params={"pageIndex":0,"pageSize":1,"tradeNo":order,"scrollId":"","fields":"tradeNo,tradeStatus,scrollId"}
    with tempfile.NamedTemporaryFile(mode="w",suffix=".json") as args:
        json.dump(params,args)
        args.flush()
        command=[str(cli),"api","call","--method","oms.trade.fullinfoget","--file",args.name]
        base={"PATH":"/usr/bin:/bin","HOME":str(Path.home()),"LANG":"en_US.UTF-8"}
        opts=dict(capture_output=True,timeout=10,stdin=subprocess.DEVNULL)
        p=subprocess.run(command,env=base,**opts)
        if p.returncode and "未找到 appkey/appsecret" in (p.stderr+p.stdout).decode("utf8","ignore").lower():
            item=existing_jky_keychain()
            if item:
                p=subprocess.run(command,env=dict(base,JKY_APP_KEY=item["app_key"],
                    JKY_APP_SECRET=item["app_secret"]),**opts)
    if p.returncode:
        if "未找到 appkey/appsecret" in (p.stderr+p.stdout).decode("utf8","ignore").lower():
            return card("jky_check","缺 CLI 授权","已安装官方 CLI，但当前进程没有可用的 CLI 应用授权。")
        return card("jky_check","未核通","CLI 查询失败，未读取成本或回写。")
    obj=json.loads(p.stdout)
    result=obj.get("result") or {}
    rows=(result.get("data") or {}).get("trades") or []
    if (str(obj.get("code"))!="200" or result.get("noPrivilegeItem") or result.get("desensitizationItem")
            or not isinstance(rows,list) or len(rows)!=1 or str(rows[0].get("tradeNo"))!=order):
        return card("jky_check","未核通","官方响应未返回唯一同号订单。")
    return card("jky_check","已实连","只读验证 1 笔同号订单，未读取成本。")


def qianchuan():
    import qianchuan_mcp
    key=os.environ.get("ERP_QIANCHUAN_MCP_KEY","").strip()
    if not key:
        return card("qianchuan_check","缺 MCP 授权","当前本机未提供此试点可用的千川 MCP 专用授权。")
    qianchuan_mcp.validate_key(key)
    import platform_auth
    auth=json.dumps({"url":qianchuan_mcp.URL,"headers":{"Access-Token":key}})
    rpc=platform_auth.open_session(auth,budget=9,request_timeout=4,
               transport=qianchuan_mcp.MacHTTPS if sys.platform=="darwin" else None)
    tools=(rpc("tools/list",{},2) or {}).get("tools") or []
    if qianchuan_mcp.REPORT not in {x.get("name") for x in tools if isinstance(x,dict)}:
        return card("qianchuan_check","未核通","官方端点已响应，但未授权全域日耗工具。")
    return card("qianchuan_check","已实连","官方端点已授权全域日耗查询；本次仅验证工具列表，未采集账户明细。")


def jky_snapshot():
    # This is an administrator-only preview of a previously authorized local
    # export. Select only explicit columns; never load cost, totals or names
    # of counterparties into the card or copy source rows into the model.
    path=ROOT/"order_sample.json"
    if path.is_symlink() or not path.is_file() or path.stat().st_size>250_000:
        return dict(title="吉客云 · 本地快照",columns=["状态"],rows=[["未找到已保存的核验样本"]],kind="source")
    data=json.loads(path.read_text())
    lines=data.get("rows",[])
    if type(lines) is not list or not 1<=len(lines)<=15 or not isinstance(lines[0],dict):
        raise ValueError("invalid snapshot shape")
    first=lines[0].get("order_no")
    if not isinstance(first,str) or not re.fullmatch(r"[A-Za-z0-9_.-]{1,80}",first):
        raise ValueError("invalid snapshot sample")
    result=[]
    for item in lines:
        if item.get("order_no")!=first:
            continue
        sku, status, qty = (item.get(k) for k in ("sku","status","qty"))
        if not isinstance(sku,str) or not isinstance(status,str) or len(sku)>80 or len(status)>32 or type(qty) is not int or qty<0:
            raise ValueError("invalid snapshot row")
        result.append([sku,status,qty])
    captured=data.get("time","")
    display=captured[:19].replace("T"," ") if isinstance(captured,str) and re.match(r"^20\d{2}-\d{2}-\d{2}",captured) else "时间未核"
    return dict(title="吉客云 · 单笔订单明细",kind="snapshot",source="已保存快照（非实时） · "+display,
                columns=["货号","订单状态","数量"],rows=result,
                metrics=[["商品行",len(result)],["数量合计",sum(row[2] for row in result)]])


def run(tool):
    try:
        return {"jky_check":jackyun,"qianchuan_check":qianchuan,"jky_snapshot":jky_snapshot}[tool]()
    except (OSError, ValueError, TypeError, KeyError, IndexError, AttributeError, subprocess.SubprocessError):
        return card(tool,"未核通","官方只读连接未通过；没有回写或回退到猜测的数字。")
