"""Loopback-only, synthetic ERP agent acceptance. Never reads a business table."""
import contextlib
import hashlib
import hmac
import json
import os
import re
from datetime import timedelta

API = "/api/agent/chat"
MARKER = "agent_pilot_synthetic_v1"
COST = "erp_admin_cost"
COST_DENIED = "当前账号无权查看成本价。"
COST_TERMS = re.compile(r"成本|毛利|利润|底价|进价|cost|margin",re.I)
TOOLS = {
    "find_order": ("按测试单号查订单状态，不返回成本", "order_no"),
    "order_lines": ("核对演示订单的商品明细与合计，不返回成本", "order_no"),
    "get_stock": ("按测试货号查可用库存", "sku"),
    "get_ad_spend": ("按测试品牌查本周逐日广告消耗", "brand"),
}
SOURCE_TOOLS = {"jky_check": ("仅核验吉客云官方 CLI 只读连接","scope"),
                "qianchuan_check": ("仅核验千川官方 MCP 全域日耗权限","scope"),
                "jky_snapshot": ("从本机已存在吉客云快照读取指定样本的脱敏明细","scope")}
ORDERS = {"DEMO-1001": {"status": "待发货", "quantity": 12}}
LINES = (("DEMO-SKU","耐磨护具","待发货",5), ("DEMO-SKU-02","备用绑带","已发货",3), ("DEMO-SKU-03","收纳袋","待发货",4))
STOCK = {"DEMO-SKU": {"available": 48}}
BRANDS = {"演示品牌A": (12600, 0, None), "演示品牌B": (3800, None, 2400)}
DAYS = ("周一","周二","周三","周四","周五","周六","周日")


def scope(db, user):
    import staff_scope
    if not user or user["role"] not in ("admin", "viewer", "sales"):
        return {}
    if user["role"] == "admin" and not user["ad_scoped"]:
        tools = {"find_order": sorted(ORDERS), "order_lines": sorted(ORDERS), "get_stock": sorted(STOCK), "get_ad_spend": sorted(BRANDS)}
        if os.environ.get("ERP_AGENT_PILOT_LIVE")=="1":
            tools.update({name:["verify"] for name in SOURCE_TOOLS})
        return tools
    if user["role"] == "sales" and not user["ad_scoped"]:
        allowed = [row[0] for row in db.execute(
            "SELECT order_no FROM agent_pilot_sales_orders WHERE user_id=? ORDER BY order_no",(user["id"],)) if row[0] in ORDERS]
        return {"find_order": allowed,"order_lines": allowed} if allowed else {}
    if user["role"] != "viewer" or not user["ad_scoped"] or not staff_scope.active(db, user["id"]):
        return {}
    brands = [row[0] for row in db.execute(
        "SELECT DISTINCT client,account_id FROM staff_ad_grants WHERE user_id=? AND account_id IS NOT NULL",
        (user["id"],)) if row[0] in BRANDS and row[1] == row[0][-1]]
    return {"get_ad_spend": sorted(brands)} if brands else {}


def plan(message, previous):
    if "吉客云" in message and "快照" in message and not COST_TERMS.search(message):
        return ["jky_snapshot","verify"],False
    if "吉客云" in message and re.search(r"连接|核验|CLI",message,re.I) and not COST_TERMS.search(message):
        return ["jky_check","verify"],False
    if "千川" in message and re.search(r"连接|核验|MCP",message,re.I) and not COST_TERMS.search(message):
        return ["qianchuan_check","verify"],False
    if COST_TERMS.search(message):
        if re.search(r"\bDEMO-SKU\b", message,re.I) or previous in ([COST,"DEMO-SKU"],["get_stock","DEMO-SKU"]):
            return [COST, "DEMO-SKU"],False
        return [COST, ""],False
    # A deterministic recognizer is intentional: the loopback model simulator
    # cannot infer business intent, and no free-text is sent to an external model.
    if re.search(r"缺|没同步|没报|缺报|那几天|哪几天|哪天", message) and previous and previous[0] == "get_ad_spend":
        return previous, True
    if "广告" in message or "消耗" in message:
        brand = re.search(r"演示品牌[A-Z]", message, flags=re.I)
        if brand:
            return ["get_ad_spend", brand.group()[:-1]+brand.group()[-1:].upper()], False
        if previous and previous[0] == "get_ad_spend":
            return previous, False
    match = re.search(r"\bDEMO-\d{4}\b", message, flags=re.I)
    detail = re.search(r"明细|列成表|汇总|只看|筛选|按数量",message)
    if detail and (match or previous and previous[0] in ("find_order","order_lines")):
        key=match.group().upper() if match else previous[1]
        return ["order_lines", key], False
    if match and "订单" in message:
        return ["find_order", match.group().upper()], False
    if "库存" in message and re.search(r"\bDEMO-SKU\b", message, flags=re.I):
        return ["get_stock", "DEMO-SKU"], False
    return None, False


def projection(tool, key, today):
    if tool == "find_order":
        return dict(title=f"订单 {key}", columns=["状态","数量"], rows=[[ORDERS[key]["status"],ORDERS[key]["quantity"]]])
    if tool == "order_lines":
        return dict(title=f"{key} · 订单商品明细", columns=["货号","商品","发货状态","数量"],
                    rows=[list(row) for row in LINES],kind="order-lines",source="ERP 模拟订单")
    if tool == "get_stock":
        return dict(title=f"库存 {key}", columns=["可用库存"], rows=[[STOCK[key]["available"]]])
    monday = today - timedelta(days=today.weekday())
    values = (*BRANDS[key], None, None, None, None)
    rows = []
    for i, (weekday, amount) in enumerate(zip(DAYS, values)):
        day = monday + timedelta(days=i)
        if day > today:
            amount = None
        status = "有数据" if amount is not None else "未同步" if day <= today else "未到日期"
        # Amount is exact cents, including zero, with no proxy or forecast.
        rows.append([day.isoformat(), weekday, amount, status])
    return dict(title=f"{key} · 本周日耗", columns=["日期","星期","消耗（元）","状态"], rows=rows, kind="spend")


def token(user, permitted, query):
    key = user["csrf"].encode()
    content = json.dumps([user["id"], user["role"], permitted, query], sort_keys=True,separators=(",",":")).encode()
    return hmac.new(key, content, hashlib.sha256).hexdigest()


def admin_cost(environ, expected, sku):
    """Fetch directly from the synthetic ERP database; never a model tool."""
    import server
    with contextlib.closing(server.connect()) as db:
        db.execute("BEGIN")
        user=server.session(db,environ)
        if not user or user["role"]!="admin" or user["ad_scoped"] or any(
                user[key]!=expected[key] for key in ("id","role","csrf")):
            raise server.ResponseError(403,COST_DENIED)
        row=db.execute("SELECT cents FROM agent_pilot_costs WHERE sku=?",(sku,)).fetchone()
        if row is None:
            return {"answer":"没有找到已核对的模拟成本价。"}
        return {"answer":"以下是 ERP 直接读取的模拟成本价，未发给模型。",
                "card":dict(title=f"{sku} · 成本价",kind="cost",columns=["单位成本（元）"],
                            rows=[[row[0]]])}


def access(environ, method, expected=None):
    import server
    err = server.ResponseError
    if environ.get('hexu.real_agent'):
        from qa import jky_assistant
        return jky_assistant.access(environ,method,expected)
    if not server.local_demo_allowed(environ) or os.getenv("ERP_AGENT_PILOT")!="1":
        raise err(404,"Agent 试点未启用")
    if method!="POST":
        raise err(405,"仅支持工作台请求")
    server.verify_origin(environ)
    with contextlib.closing(server.connect()) as db:
        if not db.execute("SELECT 1 FROM erp_settings WHERE key=? AND value='1'", (MARKER,)).fetchone():
            raise err(404,"仅支持独立模拟账套")
        user=server.session(db,environ)
        if not user:
            raise err(401,"当前会话已失效，请重新登录")
        if not hmac.compare_digest(environ.get("HTTP_X_CSRF_TOKEN","").encode(),user["csrf"].encode()):
            raise err(403,"请刷新并重新确认账号")
        permitted=scope(db,user)
        snapshot=(dict(user),permitted)
        if not permitted or (expected is not None and (
                any(snapshot[0][k]!=expected[0][k] for k in ("id","role","csrf","ad_scoped")) or permitted!=expected[1])):
            raise err(403,"授权已变更，请清空旧对话")
        return snapshot


def request(environ, method):
    import server
    from agent_pilot_runtime import run
    err=server.ResponseError

    def authorize(expected=None):
        return access(environ,method,expected)

    auth=authorize()
    user, permitted = auth
    # Never log free text or store agent transcript in ERP audit.
    args = server.parse_json(environ,max_size=4096)
    message = args.get("message")
    if set(args)-{"message","context"} or not isinstance(message,str) or not message.strip() or len(message)>160:
        raise err(400,"请输入 1–160 字的模拟查询")
    previous = None
    ctx = args.get("context")
    if ctx is not None:
        if (not isinstance(ctx,dict) or set(ctx)!={"query","proof"} or not isinstance(ctx["query"], list)
                or len(ctx["query"])!=2 or any(not isinstance(v,str) or len(v)>40 for v in ctx["query"])
                or not isinstance(ctx["proof"],str) or not re.fullmatch(r"[0-9a-f]{64}",ctx["proof"])):
            raise err(400,"对话上下文无效")
        previous = ctx["query"]
        allow_prior = (user["role"]=="admin" and not user["ad_scoped"] and previous==[COST,"DEMO-SKU"]) or previous[1] in permitted.get(previous[0],[])
        if not hmac.compare_digest(ctx["proof"],token(user,permitted,previous)) or not allow_prior:
            raise err(403,"对话授权已变更，请清空旧对话")
    query, follow_up = plan(message,previous)
    if not query:
        value=dict(answer="仅支持演示订单、演示 SKU 和品牌日耗。请选下方示例。")
    elif query[0]==COST:
        if user["role"]!="admin" or user["ad_scoped"]:
            raise err(403,COST_DENIED)
        if not query[1]:
            value=dict(answer="请指定模拟商品货号，例如 DEMO-SKU。")
        else:
            value=admin_cost(environ,user,query[1])
            authorize(auth)
            value.update(context=dict(query=query,proof=token(user,permitted,query)),runtime="erp-direct")
    else:
        tool, key = query
        if key not in permitted.get(tool,[]):
            raise err(403,"当前账号未获授权，不能查询该数据")
        def build():
            if tool in SOURCE_TOOLS:
                import agent_pilot_sources
                return agent_pilot_sources.run(tool)
            card=projection(tool,key,server.dt.datetime.now(server.CN).date())
            if tool=="order_lines":
                rows=card["rows"]
                if "只看" in message or "筛选" in message:
                    status="待发货" if "待发货" in message else "已发货" if "已发货" in message else None
                    if status:
                        rows=[r for r in rows if r[2]==status]
                        card["filter"]="仅"+status
                if "按数量" in message:
                    rows=sorted(rows,key=lambda r:r[3],reverse=("升序" not in message and "从小到大" not in message))
                card["rows"]=rows
                card["metrics"]=[["商品行",len(rows)],["数量合计",sum(r[3] for r in rows)]]
            if tool=="get_ad_spend":
                card["source"]="千川日耗 · 模拟快照"
                total=sum(r[2] for r in card["rows"] if r[2] is not None)
                card["metrics"]=[["已报消耗",f"¥{total/100:,.2f}"],["已同步天数",sum(r[2] is not None for r in card["rows"])]]
            return card
        try:
            result=run(permitted, query, build, lambda: authorize(auth))
            # Mocked unit tests can return no value; production path always uses
            # the tool result produced inside the authenticated MCP callback.
            if not isinstance(result,dict):
                raise RuntimeError("missing authenticated tool result")
        except (RuntimeError,OSError) as exc:
            raise err(503,"本地 Harness 未完成检查，请核对模型配置或网络") from exc
        authorize(auth)
        missing = [r[1] for r in result["rows"] if result.get("kind")=="spend" and r[3]=="未同步"]
        answer = ("未同步："+ "、".join(missing)+"。未到日期不计入。" if missing else "截至今天，演示数据没有待同步日期。") if follow_up else ("数据由 ERP 读取并按当前权限整理。" if tool in SOURCE_TOOLS else "以下为 ERP 返回的模拟数据。")
        value=dict(answer=answer,card=result,context=dict(query=query,proof=token(user,permitted,query)),runtime="harness-real" if os.getenv("ERP_AGENT_PILOT_LIVE")=="1" else "harness")
    return 200,server.json_bytes(value),"application/json",[("Cache-Control","private, no-store")]
