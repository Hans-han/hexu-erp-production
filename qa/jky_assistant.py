"""Full local ERP only. DeepSeek Harness routes a fixed read view; never receives result rows or identifiers."""
from contextlib import closing
from collections import Counter
from datetime import date, timedelta
from decimal import Decimal
import hmac
import os
import re

from agent_pilot_runtime import ERP_VIEW_TOOL, ERP_VIEWS, MODEL_ID, MODEL_VERSION

import server
import full_runtime
import staff_modules
import sales_scope
import unicodedata

ROUTES={'/api/agent/chat','/api/agent/file','/api/agent/key'}
WORDS=re.compile('订单|销售单|明细|网店|状态|待审核|审核中|审核|核价|物流|快递|运单|在途|发货|签收|仓库|库存|可用量|成本|售价|价格|商品|货号|数量|汇总|最近|最新|合计|查询|列表|销售额|广告|客户|财务|统计|表格|图表|趋势|日耗|消耗|柱状图|柱形图|折线图|分布图|分布|千川|异常|复核|改价|修改|删除|取消|写入|退款|开票|付款')
CHART=re.compile(r'图表|柱状图|柱形图|折线图|分布图|趋势|画.*图')

def local_rules():
    return os.getenv('ERP_LOCAL_CONTEXT')=='acceptance' and os.getenv('ERP_LOCAL_RULES')=='1'

def allowed(db,user):
    if full_runtime.enabled():
        return bool(user and server.internal_workspace(user) and not server.ai_reader(user)
                    and ((user['role']=='admin' and not server.reserved_staff(user['name']) and staff_modules.selection(db,user) is None)
                         or (user['role']=='sales' and {'order_assistant','sales'}<=set(staff_modules.selection(db,user) or []))))
    return bool(os.getenv('ERP_LOCAL_CONTEXT')=='acceptance' and not server.demo_mode()
                and user and not user['ad_scoped'] and not server.ai_reader(user)
                and ((user['name']=='localadmin' and user['role']=='admin' and staff_modules.selection(db,user) is None)
                     or (user['role']=='sales' and {'order_assistant','sales'}<=set(staff_modules.selection(db,user) or [])
                         and server.business_desks.allowed(user,'/api/sales-desk')))
                and db.execute("SELECT 1 FROM erp_settings WHERE key='local_jky_ledger' AND value='acceptance-v1'").fetchone())

def access(env,method,expected=None):
    if method!='POST' or env.get('REMOTE_ADDR')!='127.0.0.1':
        raise server.ResponseError(403,'仅限本机验收')
    server.verify_origin(env)
    with closing(server.connect()) as db:
        user=server.session(db,env)
        if not allowed(db,user) or not hmac.compare_digest(user['csrf'].encode(),env.get('HTTP_X_CSRF_TOKEN','').encode()):
            raise server.ResponseError(403,'当前账号无权查询或会话已变更，请重新登录')
        scope=None
        if user['role']=='sales':
            if env.get('PATH_INFO')!='/api/agent/chat' and not (
                    env.get('PATH_INFO')=='/api/agent/file' and os.getenv('ERP_LOCAL_CONTEXT')=='acceptance'
                    and 'materials' in (staff_modules.selection(db,user) or [])
                    and db.execute('SELECT 1 FROM staff_sales_scopes WHERE user_id=? UNION ALL SELECT 1 FROM staff_order_pool WHERE user_id=?',
                                   (user['id'],user['id'])).fetchone()):
                raise server.ResponseError(403,'销售账号仅支持查询授权范围内的订单')
            scope=sales_scope.for_user(db,user,orders=True)
            if scope is None:
                raise server.ResponseError(403,'未配置销售范围')
        auth=(dict(user),scope)
        if expected is not None and expected!=auth:
            raise server.ResponseError(403,'登录已变更，请重新查询')
        return auth

def classify(words,proxy,uid=None):
    if not words or not all(WORDS.fullmatch(w) for w in words):
        raise server.ResponseError(400,'请说明要查订单、物流、库存或成本')
    flags=set(words)
    if '成本' in flags:
        view='cost'
    elif flags & {'千川','广告','日耗','消耗'}:
        view='ads_daily' if flags & {'日耗','消耗','趋势','折线图'} else 'unsupported'
    elif flags & {'物流','快递','运单','在途','发货','签收'}:
        view='shipping'
    elif flags & {'仓库','库存','可用量'}:
        view='stock'
    elif flags & {'订单','销售单'}:
        view='summary' if flags & {'分布图','分布','汇总','统计'} and not flags & {'待审核','审核中'} else 'orders'
    else:
        view='unsupported'
    return verify_view(view,proxy,uid)

def verify_view(view,proxy,uid=None):
    if full_runtime.enabled() or local_rules() or view not in ERP_VIEWS:
        return view
    # DSH sees a single enumerated operation and a generic receipt, never the
    # user's text, local identifiers, chart data, permissions or result rows.
    import agent_pilot_runtime
    token=agent_pilot_runtime.account.set(uid)
    try:
        result=agent_pilot_runtime.run({ERP_VIEW_TOOL:[view]},(ERP_VIEW_TOOL,view),
              lambda:{'view':view},lambda:None,live=True,proxy=proxy)
        if result!={'view':view}:
            raise RuntimeError('invalid view receipt')
    except (RuntimeError,OSError):
        raise server.ResponseError(503,'DeepSeek Harness 未完成只读查询，请核对模型密钥或网络') from None
    finally:
        agent_pilot_runtime.account.reset(token)
    return view

def money(cents):
    return '—' if cents is None else f'{Decimal(cents)/100:,.2f}'

def read(path,view,text,q,limit,*,scope):
    if scope is not None and view!='orders':
        raise server.ResponseError(403,'销售账号仅支持查询授权范围内的订单')
    from qa import local_wms
    import jackyun_report,order_snapshot,source_calibration
    chart=None
    if view=='ads_daily':
        if q:
            raise server.ResponseError(400,'仅支持查看千川全域日耗，请勿添加账号或客户筛选')
        from qa.local_stats import report
        result=report(path.parent,path,{'view':'cash'})
        snap={r['day']:r for r in result['spend']}
        if not snap:
            raise server.ResponseError(409,'本机暂无千川全域日耗，请先核对同步状态')
        total=0
        latest=date.fromisoformat(max(snap))
        rows=[]
        points=[]
        for n in reversed(range(14)):
            day=(latest-timedelta(days=n)).isoformat()
            r=snap.get(day)
            cents=r['spend'] if r else None
            points.append(dict(label=day,value=(cents/100 if cents is not None else None)))
            state='已报' if cents is not None else ('日报缺金额' if r else '未同步')
            total+=cents is not None
            rows.append([day,money(cents),state])
        chart=dict(kind='line',label='全域消耗（元）',points=points,default=bool(CHART.search(text)))
        return dict(answer=f'截至最新日报 {latest.isoformat()} 的 14 日窗口：{total} 天有已核全域消耗。其余未核，不按零计算。广告消耗不等于付款。',
                    card=dict(kind='jky',title='千川全域日耗趋势',columns=['日报日期','全域消耗（元）','状态'],
                              rows=rows,source='千川日报 · '+latest.isoformat(),chart=chart),
                    runtime='harness-real',model=MODEL_ID,model_version=MODEL_VERSION)
    if view=='stock':
        target=os.getenv('ERP_JKY_INVENTORY_FILE')
        if not target:
            raise server.ResponseError(409,'本机暂无可用的吉客云库存快照')
        data=jackyun_report.load_report(target)
        keys=['goodsNo','goodsName','skuName','warehouseName','useQuantity']
        rows=[[str(r.get(k) if r.get(k) is not None else '—') for k in keys] for r in data['rows']
              if not q or any(q.casefold() in str(r.get(k,'')).casefold() for k in keys[:4]+['skuBarcode','skuId'])]
        title,cols,total='可用库存',['货号','商品','规格','仓库','可用量'],len(rows)
    elif view in ('shipping','summary'):
        params={'query':q,'limit':str(limit)}
        if view=='summary' and (q or any(w in text for w in ('待审核','审核中','在途','待发货'))):
            raise server.ResponseError(400,'状态汇总仅支持全部订单，请改查订单明细')
        if '待审核' in text:params['audit']='待审核'
        elif '审核中' in text:params['audit']='审核中'
        for word in ('在途','已签收','待发货','已揽收','已发货','部分发货'):
            if word in text:params['logistics']='发货在途' if word=='在途' else word
        data=local_wms.read(path,params)
        if view=='summary':
            title,cols='订单审核状态分布',['审核状态','订单数']
            rows=[[k,v] for k,v in data['audit_counts'].items()]
            total=sum(data['audit_counts'].values())
            chart=dict(kind='bar',label='订单数（单）',points=[dict(label=k,value=v) for k,v in rows],default=bool(CHART.search(text)))
        else:
            title,cols='订单物流',['吉客云单号','网店单号','审核','物流','承运商','运单号','仓库']
            rows=[[r[k] or '—' for k in ('order_no','web_order_no','audit_status','logistics_status','carrier','tracking_no','warehouse')] for r in data['rows']]
        if view!='summary':total=data['total']
    else:
        audit='1010' if '待审核' in text else '1020' if '审核中' in text else None
        with closing(server.connect()) as db:
            data=order_snapshot.page(path,q=q,limit=limit,ledger=db,audit=audit,scope=scope,
                pricing='review' if '复核' in text or '核价异常' in text else '')
            if data['state'] not in ('ready','stale'):
                raise server.ResponseError(409,'请核对吉客云快照状态')
            total=data['total']
            title,cols='销售单明细',['吉客云单号','网店单号','下单时间','商品','SKU','状态','数量','商品销售金额（元）']
            if view=='cost':
                title='成本核对'
                cols+=['成本（元）','成本依据']
                evidence=source_calibration.report_rows()
            rows=[]
            for r in data['rows']:
                line=[r['order_no'],r['web_order_no'] or '—',r['ordered_at'] or '—',r['goods_name'],r['sku'],
                      r['status_name'] or order_snapshot.STATUS_NAMES.get(r['status'],'—'),r['qty'],money(r['sale_cents'])]
                if view=='cost':
                    cost=source_calibration.project(db,r,admin=True,evidence=evidence)
                    line+=[money(cost['cost_cents']),cost['cost_source']]
                rows.append(line)
    if view=='orders' and CHART.search(text) and rows:
        status_by_order={}
        for line in rows[:limit]:
            status_by_order.setdefault(line[0],line[5])
        tallies=Counter(status_by_order.values())
        chart=dict(kind='bar',label='表内样本订单数（单）',
                   points=[dict(label=k,value=n) for k,n in tallies.most_common()],default=True)
    unit='单' if view in ('shipping','summary') else '行'
    answer=f'共 {total:,} {unit}' + (f'，显示前 {limit} {unit}' if total>limit and view!='summary' else '')
    if view=='summary':answer+='，按吉客云单号去重'
    if view=='orders':answer+='，金额为原单商品销售金额，未扣除取消或售后'
    if view=='orders' and chart:answer+='；图按表内订单号去重，不代表全量'
    if scope is not None:
        title='共享订单池明细' if scope.pooled else '我的销售单明细'
        visible='共享订单池' if scope.pooled else '本人负责的订单'
        answer=visible+'中未找到匹配记录' if not total else '仅'+visible+' · '+answer
    if data.get('state')=='stale':answer+=' · 快照已过期'
    card=dict(kind='jky',title=title,columns=cols,
        source='吉客云订单快照 '+str(data['observed_at']),rows=rows if view=='summary' else rows[:limit],
        filter=('关键词 '+q) if q else None)
    if chart:card['chart']=chart
    result=dict(answer=answer,card=card,runtime='harness-real',model=MODEL_ID,model_version=MODEL_VERSION)
    if view=='orders' and scope is None and rows:
        result['pricing_lines']=[r['line_id'] for r in data['rows'][:limit]]
    return result

def preview_intent(text):
    match=re.fullmatch(r'(?:请|帮我|请帮我)?(?:打开|跳转到?|进入|去|查看)?(批量核价|核价|批量开票)(?:页面|模块|预览|工作台)?[。！]?',text.strip())
    return ('invoice_preview' if match[1]=='批量开票' else 'pricing_preview') if match else None


def request(env,method):
    auth=access(env,method)
    payload=server.parse_json(env,max_size=4096)
    if 'nav' in payload:
        from qa import agent_navigation
        result=agent_navigation.respond(auth,payload,env)
        access(env,method,auth)
        return 200,server.json_bytes(result),'application/json',[('Cache-Control','private, no-store')]
    if 'focus' in payload and (os.getenv('ERP_LOCAL_CONTEXT')=='acceptance' or full_runtime.automation()):
        if full_runtime.automation() and payload.get('focus') not in ('pin','unpin','tick','schedule','seen','stop','list'):
            raise server.ResponseError(403,'正式报表仅允许配置本人订阅')
        from qa import focus
        result=focus.handle(auth,payload,env['hexu.real_agent'][0],lambda:access(env,method,auth))
        access(env,method,auth)
        return 200,server.json_bytes(result),'application/json',[('Cache-Control','private, no-store')]
    if 'usage' in payload and os.getenv('ERP_LOCAL_CONTEXT')=='acceptance':
        import ai_usage
        with closing(server.connect()) as db,db:
            if payload.get('usage')=='prices':
                db.execute('BEGIN IMMEDIATE')
                access(env,method,auth)
                ai_usage.agent_prices(db,auth[0],MODEL_ID,payload)
            elif payload!={'usage':'report'}:
                raise ValueError('请选择用量或费率')
            result=ai_usage.agent_report(db,auth[0],MODEL_ID)
            access(env,method,auth)
        return 200,server.json_bytes(result),'application/json',[('Cache-Control','private, no-store')]
    if ('message' in payload and os.getenv('ERP_LOCAL_CONTEXT')=='acceptance' and not full_runtime.enabled()
            and ('brief' not in payload or payload['brief']=='ask')):
        from qa import agent_finance, agent_review
        mode=agent_review.intent(payload['message'])
        if mode:
            path,proxy=env['hexu.real_agent']
            result=agent_review.respond(path,auth,payload,mode,proxy,lambda: access(env,method,auth))
            access(env,method,auth)
            return 200,server.json_bytes(result),'application/json',[('Cache-Control','private, no-store')]
        view=agent_finance.intent(payload['message'])
        if view:
            agent_finance.authorize(auth)
            if set(payload)-{'message','brief','ref'} or payload.get('ref','')!='':
                raise server.ResponseError(400,'财务预检按本机账套统计，请单独提问')
            path,proxy=env['hexu.real_agent']
            live=not local_rules() and os.getenv('ERP_LOCAL_DEEPSEEK')=='1'
            fallback=False
            if live:
                try:
                    verify_view(view,proxy,auth[0]['id'])
                except server.ResponseError as exc:
                    if exc.status!=503:raise
                    live=False
                    fallback=True
            access(env,method,auth)
            result=agent_finance.report(path,auth,view)
            access(env,method,auth)
            if live:
                result.update(runtime='harness-real',model=MODEL_ID,model_version=MODEL_VERSION)
            else:
                result.update(runtime='erp-query',model='ERP',model_version='1')
                result['answer']+=(' DeepSeek 暂不可用，已用本地规则核对。' if fallback else ' 由本地规则核对。')
            from qa.assistant_history import history
            history(auth,'save',entry=dict(text=payload['message'],finance=view))
            return 200,server.json_bytes(result),'application/json',[('Cache-Control','private, no-store')]
    if 'brief' in payload and (os.getenv('ERP_LOCAL_CONTEXT')=='acceptance' or full_runtime.automation()):
        from qa import agent_brief
        result=agent_brief.respond(auth,payload,*env['hexu.real_agent'])
        access(env,method,auth)
        return 200,server.json_bytes(result),'application/json',[('Cache-Control','private, no-store')]
    if 'batch' in payload:
        from qa import agent_brand
        if payload['batch']=='review':
            from qa import agent_review
            result=agent_review.selection(env['hexu.real_agent'][0],auth,payload)
        elif payload['batch']=='ad_excel':
            from qa import agent_ad_excel
            result=agent_ad_excel.read(auth,payload)
        elif payload['batch']=='ad_status':
            if (set(payload)!={'batch'} or auth[0]['role']!='admin' or auth[1] is not None
                    or auth[0]['ad_scoped'] or not server.business_desks.allowed(auth[0],server.business_desks.MONITOR)):
                raise server.ResponseError(403,'当前账号无法查看采集状态')
            import qc_intraday
            result=qc_intraday.status()
        elif payload['batch'] in ('handoff','resolve'):
            from qa import agent_tasks
            result=agent_tasks.update(env['hexu.real_agent'][0],auth,payload,lambda:access(env,method,auth))
        else:
            result=agent_brand.read(env['hexu.real_agent'][0],auth,payload)
        access(env,method,auth)
        return 200,server.json_bytes(result),'application/json',[('Cache-Control','private, no-store')]
    text=payload.get('message')
    if set(payload)!={'message'} or not isinstance(text,str) or not 1<=len(text)<=160:
        raise server.ResponseError(400,'请输入查询内容')
    scope=auth[1]
    preview=preview_intent(text)
    if preview:
        if scope is not None or auth[0]['role']!='admin':
            raise server.ResponseError(403,'销售账号不能进入核价或财务批量开票。可在品牌工作台转交核价或填写开票申请。')
        verify_view(preview,env['hexu.real_agent'][1],auth[0].get('id'))
        access(env,method,auth)
        answer='仅查看已审核的开票申请，未勾选、导出或开票。' if preview=='invoice_preview' else '打开核价工作台，不会保存价格。'
        result=dict(answer=answer,preview=preview)
        if full_runtime.enabled() or local_rules():
            result.update(runtime='erp-query',model='ERP',model_version='1')
        else:
            result.update(runtime='harness-real',model=MODEL_ID,model_version=MODEL_VERSION)
        if os.getenv('ERP_LOCAL_CONTEXT')=='acceptance':
            from qa.assistant_history import history
            history(auth,'save',entry=dict(text=text,result=dict(answer=answer)))
        return 200,server.json_bytes(result),'application/json',[('Cache-Control','private, no-store')]
    if scope is not None:
        normalized=re.sub(r'[\W_]+','',unicodedata.normalize('NFKC',text).casefold())
        if re.search('成本|毛利|利润|底价|进货|进价|采购价|供货价|拿货价|供方价|出库价|cost|margin|profit',normalized):
            raise server.ResponseError(403,'销售账号无权查看商品成本价。可以查询本人负责的订单和销售金额。')
        if re.search('复核|核价|库存|物流|运单|汇总|统计|财务|广告|密钥|其他销售|别人的',normalized):
            raise server.ResponseError(403,'销售账号仅支持查询授权范围内的订单')
    if re.search('修改|改价|删除|写入|付款|退款|开票|取消订单|sk-|密码|密钥',text):
        raise server.ResponseError(400,'仅支持只读查询，请勿输入密钥')
    if re.search(r'昨天|昨日|今天|今日|本周|上周|本月|上月|前天|\d+月|\d+天|\d{4}-\d|利润|销售额|已取消|已完成|按品牌|按客户|排序',text):
        raise server.ResponseError(400,'暂不支持该筛选或计算，请在销售单或业绩报表中查询')
    label=re.search(r'[「“"]([^」”"]{1,80})[」”"]',text)
    n=re.search(r'(\d{1,3})\s*[笔单行条]',text)
    limit=max(1,min(50,int(n[1]))) if n else 10
    terms=text.replace(label[0],'') if label else text
    if n:terms=terms.replace(n[0],'')
    ids=re.findall(r'[a-zA-Z0-9][\w./:-]*',terms,re.ASCII)
    ids=[x for x in ids if x.lower() not in ('sku','erp','wms')]
    if len(ids)>1 or (label and ids):
        raise server.ResponseError(400,'每次请查一个单号或「商品关键词」')
    q=label[1].strip() if label else (ids[0] if ids else '')
    # Reject unsupported filters rather than silently drop them.
    remainder=WORDS.sub('',terms)
    if ids:remainder=remainder.replace(ids[0],'')
    remainder=re.sub('筛选|筛出|只看|只要|请|帮|本人|负责|我|查|一下|看看|看|列出|显示|给|找|的|有|多少|几|单号|编号|全部|所有|表|按|把|做|画|成|前|行|条|笔|吉客云|信息|目前|现有|什么|是|吗|了|哪|些|这|个|商品名|名|快照|sku|erp|wms|[，。：、？:,.? ]','',remainder,flags=re.I)
    if remainder or ('待审核' in terms and '审核中' in terms):
        raise server.ResponseError(400,'请一次查询一种状态，商品关键词请用「」括起，例如 查库存「洁面」')
    words=WORDS.findall(terms)
    if not words and q:words=['订单']
    if set(words)&{'待审核','审核中'} and not set(words)&{'物流','库存','订单','销售单','成本','广告'}:words.append('订单')
    path,proxy=env['hexu.real_agent']
    view=classify(words,proxy,auth[0]["id"])
    if scope is not None and view!='orders':
        raise server.ResponseError(403,'销售账号仅支持查询授权范围内的订单')
    if '成本' in terms and view!='cost' or ('库存' in terms and view!='stock') or (
            any(k in terms for k in ('物流','快递','运单','在途','发货','签收')) and view!='shipping'):
        raise server.ResponseError(400,'查询类别不明确，请单独查成本、库存或物流')
    if view=='unsupported':
        raise server.ResponseError(400,'支持销售单、审核状态、物流、库存、成本和千川全域日耗查询')
    access(env,method,auth)
    result=read(path,view,terms,q,limit,scope=scope)
    access(env,method,auth)
    if full_runtime.enabled() or local_rules():
        result.update(runtime='erp-query',model='ERP',model_version='1')
    if os.getenv('ERP_LOCAL_CONTEXT')=='acceptance':
        from qa.assistant_history import history
        history(auth,'save',entry=dict(text=text,query=[view,terms,q,limit]))
    return 200,server.json_bytes(result),'application/json',[('Cache-Control','private, no-store')]
