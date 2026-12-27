"""Read-only routing. Return fixed workspace destinations, never a URL or a business command."""
from contextlib import closing
import http.client
import json
import os
import re
import threading
import unicodedata
from urllib.parse import urlsplit

import agent_read
import business_desks as desks
import full_runtime
import server
import staff_modules
from qa import local_books


# Canonical visible entries in ui-preview/src/localModules.js. Old labels
# resolve to the merged screen rather than resurrecting a retired page.
EXTENSIONS = {
    '销售与运营': (
        ('catalog','产品管理','产品资料'),
        ('materials-bind','绑定产品辅料管理','产品辅料 辅料管理'),
        ('platform-orders','平台订单','网店订单'),
        ('after-orders','售后订单','退换货 售后管理'),
        ('restock','补货建议','补货'),
        ('restock-all','全平台补货建议','全平台补货'),
        ('dispatch','自发货管理','自发货'),
        ('order-center','订单管理','订单中心'),
        ('order-rules','订单规则',''),
        ('dispatch-label','订单标发','标记发货'),
        ('ops-plan','运营计划','运营排期'),
        ('ops-tasks','运营待办','运营任务')),
    '往来与财务': (
        ('inbox','进款池','往来管理'),('incoming','进款单',''),
        ('receipts','收款单',''),('ledger','往来流水','资金流水'),
        ('settle','财务结算','结算单'),('match','订单对账','财务对账'),
        ('ad-invoices','广告发票结算中心','广告发票 广告结算'),
        ('profit','利润报表','利润分析'),('expenses','费用管理','费用明细'),
        ('ar-report','应收报告','应收报表')),
    '统计': (
        ('fund-report','资金报表','资金一盘表'),
        ('analysis','销售仪盘表','销售分析 销售看板 销售销量统计 销量统计 产品表现 节日大屏 报表模板 自定义指标')),
}


def catalog(db,user,env):
    """Construct a new permission-filtered menu for this request only."""
    entries=[]
    def add(key,label,group,page,aliases='',*,view=None,desk=None,initial=None,hint='',workflow=False):
        route=dict(page=page)
        if view:
            route['view']=view
        if desk:
            route['work']=dict(name=desk)
            if initial:
                route['work']['initial']=initial
        data=dict(id=key,label=label,group=group,route=route,mode='workflow' if workflow else 'navigate',
                  hint=hint or ('进入原页面核对，确认后再提交' if workflow else '打开页面查看'))
        entries.append((data,(label,*aliases.split())))

    if user['ad_scoped'] or user['role'] not in ('admin','sales'):
        return []
    admin=user['role']=='admin'
    sales=user['role']=='sales'
    local=os.getenv('ERP_LOCAL_CONTEXT')=='acceptance' and not full_runtime.enabled()
    selected=staff_modules.selection(db,user)
    def granted(*keys):
        return selected is None or all(k in selected for k in keys)
    def desk_ok(path,write=False):
        return desks.allowed(user,path,write) and staff_modules.permits(selected,path,{}, {})

    ads=granted('ads') and agent_read.allowed(user,False)
    selling=desk_ok(desks.SALES)
    write=selling and desk_ok(desks.SALES,True)
    collection=desk_ok(desks.COLLECTION)
    if admin and selling and collection:
        add('home','老板经营驾驶舱' if local else '经营总盘','工作台','home',
            '老板经营驾驶舱 老板驾驶舱 经营概况 经营概览 经营总盘 经营驾驶舱 驾驶舱 首页 工作台')
    if ads:
        add('ads','广告客户清单','客户与广告','ads','广告 客户清单 客户与广告 广告看板 广告面板 千川')
        add('ad-accounts','投放账户','客户与广告','ads','账户日耗 广告账户 广告消耗 广告余额',view='accounts')
        if desk_ok(desks.MONITOR):
            add('ad-monitor','余额预警与报表','客户与广告','desk','余额预警 广告报表 广告日报 消耗差额 赠款消耗 非赠款消耗',desk='ad-monitor')
            if local and admin and selling:
                add('ad-materials','广告素材分析','客户与广告','ads',
                    '素材分析 素材明细 广告素材 素材库 首发素材 优质素材 千川优质 首发 优质 方舟素材',view='materials',
                    hint='查看方舟视频库的首发和优质素材')
        if admin:
            add('brand-spend','品牌日耗','客户与广告','ads','品牌消耗 千川品牌日报',view='brands')
            if server.manages_contracts(user):
                add('contracts','返点合同','客户与广告','contracts','返点规则 合同管理',workflow=True)
    if selling:
        add('orders','销售单','销售','trade','订单 订单明细 销售订单 销售单明细',view='orders')
        if write:
            add('invoice-request','开票申请','销售','trade','申请开票 销售开票',view='orders',workflow=True,
                hint='先选销售单，核对抬头、票种和明细后提交申请')
            if granted('after'):
                add('after','售后工单','销售','trade','售后',view='orders',workflow=True,hint='选择原单后进入售后工单')
            if granted('performance'):
                add('performance','销售业绩','销售','trade','业绩 业绩报表 实时业绩 昨日业绩',view='performance')
        if granted('crosscheck'):
            if local and os.getenv('ERP_FINANCE_REHEARSAL')!='1' and (sales or user['name']=='localadmin'):
                add('auto-review','我的异常' if sales else '自动校对','销售','auto-review',
                    '异常分配 整单校对 自动匹配 销售派单 我的异常' if admin else '个人异常 我的异常订单',
                    workflow=True,hint='核对整单、跟进异常' if sales else '查看匹配率、分配异常和确认送审')
            add('crosscheck','订单校对','销售','crosscheck','订单核对 双单号 销售校对')
        if granted('my_products'):
            add('my_products','商品资料' if admin else '产品管理','销售','my_products','我的商品 销售产品 商品管理')
        if local and granted('my_clients','my_quotes'):
            add('distribution','分销客户关系','销售','distribution','分销客户关系维护 客户关系 店铺归属 结算主体 协议价',workflow=write)
        if sales:
            for key,label,aliases in (
                    ('sales_follow','客户跟进','跟进待办 销售跟进'),
                    ('my_clients','客户档案','我的客户 客户列表'),
                    ('my_quotes','销售报价单','报价 客户报价 我的报价 客户价格'),
                    ('repurchase','复购提醒','回购提醒 复购')):
                if granted(key):
                    add(key,label,'销售',key,aliases)
        if admin:
            add('wms','物流工作台','分销','trade','物流 WMS 快递 物流状态 自发货物流',view='wms')
            add('stock','商品与库存','分销','trade','库存 分仓库存 仓库 库存管理',view='stock')
            add('groups','开团管理','分销','trade','开团 团次',view='groups')
            add('products','商品档案','分销','products','商品目录')
            add('pool','财务开票池','财务','desk','开票池 待开票 财务审核 开票审核 待审发票',desk='sales-desk',initial='pool',workflow=write)
            if write:
                add('pricing','客户核价与进项','校准维护','trade','核价 价格核对 客户核价 进项 进项票 进项发票',view='pricing',workflow=True)
                add('batch','批量核价','校准维护','desk','订单核价 价目表',desk='sales-desk',initial='batch',workflow=True)
                add('names','商品品名映射','校准维护','names','品名映射 品名校对 名称映射',workflow=True)
                add('alignment','开票品名对应','校准维护','trade','品名对应 品名校准',view='alignment',workflow=True)
                add('maintenance','资料维护','校准维护','trade','商品名称维护 文件名维护',view='maintenance',workflow=True)
                add('bulk','批量开票','财务','desk','税局导入 开票导出 税局批量开票 电子税务局',desk='sales-desk',initial='bulk',
                    workflow=True,hint='仅查看已审核申请，选单并核对后再导出')
    if collection:
        editable=desk_ok(desks.COLLECTION,True)
        for key,label,initial,aliases in (
                ('collection','回款与核销',None,'催款 催收 回款 应收池 回款核销 核销'),
                ('unpaid','未回款','open','未收款 欠款 未核销'),
                ('late','逾期应收','late','逾期催款 逾期')):
            add(key,label,'应收','desk',aliases,desk='collection-desk',initial=initial,workflow=editable)
        if admin:
            add('receivables','应收确认','应收','desk','应收核对',desk='collection-desk',initial='candidates',workflow=editable)
    if admin:
        add('finance','财务总览','财务','finance','财务 财务概览')
        for view,label,aliases in (('receive','客户应收','应收账款'),('pay','品牌应付','应付账款'),('funds','客户资金','预存 垫款')):
            add(view,label,'财务','finance',aliases,view=view)
        if selling and collection and ads:
            if local:
                add('structure','系统结构','工作台','structure','系统架构 模块地图')
                if os.getenv('ERP_FINANCE_REHEARSAL')!='1':
                    add('exceptions','异常工作台','工作台','异常订单 异常处理 送审异常')
            hidden=set(local_books._read(db,user['id'],'modules')['rows'])
            for group,items in EXTENSIONS.items():
                for key,label,aliases in items:
                    if key not in hidden:
                        add(key,label,group,'suite',aliases,view=key)
        add('staff','账号管理','设置','staff','员工管理 账户管理 权限管理 模块分配',workflow=True)
        add('feishu-setup','飞书机器人接入','设置','feishu-setup','飞书配置 飞书机器人 飞书企业接入',workflow=True)
        add('feishu','我的飞书','设置','feishu','飞书 飞书日报 日报订阅 飞书绑定',workflow=True)
    if server.local_archive_access(env,user,db) and (admin or env['hexu.local_archive'][1]=='private'):
        add('archive','资料空间','设置','archive','资料库 文件归档 资料归档 本地资料',workflow=True)
    add('settings','设置','设置','settings','系统设置 个人设置')
    return entries


_SLOTS=threading.BoundedSemaphore(2)
_NAV=re.compile(r'打开|进入|切换到|跳转|带我去|导航|帮我找|我要看|我想看|去哪|哪里|在哪|怎么进|怎么找|入口|界面|页面|模块')
_DENY=re.compile(r'不要|不必|不用|别|禁止|取消|代办|代我|确认提交|提交|直接开|开具|同意|批准|删除|清空|改价|修改|回写|转账|付款|密码|密钥|token|sk-',re.I)
_QUERY=re.compile(r'有多少|有几|列出|给我算|导出|下载|生成|这批|这些|这组|本月|上月|今天|昨天|最近|本周|上周|[0-9]')


def _model_choice(options,tokens,uid,proxy):
    """Resolve ambiguity only. Neither free text nor identifiers leave the process."""
    import agent_pilot_key
    import ai_usage
    from agent_pilot_runtime import MODEL_ID
    key=agent_pilot_key.credential()
    if not key:
        return None
    labels=[entry['label'] for entry in options]
    schema=dict(type='object',properties={'label':dict(type='string',enum=labels)},
                required=['label'],additionalProperties=False)
    body=dict(model=MODEL_ID,max_tokens=80,thinking=dict(type='disabled'),stream=False,
              system='只在候选页面中选择最符合业务词的一个，不执行任何操作。',
              messages=[dict(role='user',content=' '.join(tokens))],
              tools=[dict(name='select_page',description='选择页面',input_schema=schema)],
              tool_choice=dict(type='tool',name='select_page'))
    if proxy:
        p=urlsplit(proxy)
        if p.scheme!='http' or p.hostname not in ('localhost','127.0.0.1') or not p.port:
            return None
        conn=http.client.HTTPSConnection(p.hostname,p.port,timeout=3)
        conn.set_tunnel('api.deepseek.com',443)
    else:
        conn=http.client.HTTPSConnection('api.deepseek.com',timeout=3)
    try:
        with ai_usage.agent_request(uid,'navigation',MODEL_ID) as record:
            conn.request('POST','/anthropic/v1/messages',json.dumps(body).encode(),
                         {'Content-Type':'application/json','x-api-key':key,'anthropic-version':'2023-06-01'})
            response=conn.getresponse()
            if response.status!=200:
                return None
            result=json.loads(response.read(32768))
            record(result.get('usage'))
            for item in result['content']:
                fields=item.get('input')
                if item.get('name')=='select_page' and isinstance(fields,dict) and set(fields)=={'label'}:
                    if fields['label'] in labels:
                        return fields['label']
    finally:
        conn.close()
    return None


def _suggest(entries,message,uid,proxy):
    text=re.sub(r'[\s，,。！？?!、]+','',unicodedata.normalize('NFKC',message)).lower()
    if _DENY.search(text):
        return [],False
    if text in ('导航','模块导航','功能目录','全部功能','我的模块','有哪些模块','我能做什么','功能列表'):
        return [entry for entry,_ in entries],False
    # Only route explicit navigation or an exact menu label. Do not consume
    # questions about records or silently discard a date/account filter.
    intent=_NAV.search(text)
    if _QUERY.search(text) and not any(text==word.lower() for _,words in entries for word in words):
        return [],False
    # Quoted text may be a customer, SKU or order. It cannot identify a page.
    text=re.sub(r'「[^」]*」|“[^”]*”|"[^"]*"','',text)
    matches=[]
    for entry,words in entries:
        hits=[word for word in words if text==word.lower() or (intent and word.lower() in text)]
        if hits:
            best=max(hits,key=len)
            matches.append((entry,best,text.index(best.lower())))
    matches.sort(key=lambda m:(-len(m[1]),m[2]))
    picked=[]
    for entry,word,pos in matches:
        if any(word in seen for _,seen,_ in picked):
            continue
        picked.append((entry,word,pos))
        if len(picked)==4:
            break
    actions=[entry for entry,_,_ in picked]
    if (len(actions)>1 and not full_runtime.enabled() and os.getenv('ERP_LOCAL_CONTEXT')=='acceptance'
            and os.getenv('ERP_LOCAL_RULES')!='1' and os.getenv('ERP_LOCAL_DEEPSEEK')=='1'
            and _SLOTS.acquire(blocking=False)):
        try:
            tokens=[word for _,word,_ in sorted(picked,key=lambda m:m[2])]
            label=_model_choice(actions,tokens,uid,proxy)
            if label and any(item['label']==label for item in actions):
                actions.sort(key=lambda item:item['label']!=label)
                return actions,True
        except (ValueError,TypeError,OSError,AttributeError,KeyError,RuntimeError,http.client.HTTPException):
            pass
        finally:
            _SLOTS.release()
    return actions,False


def respond(auth,payload,env):
    user,scope=auth
    if (user['role'] not in ('admin','sales') or user['ad_scoped']
            or (user['role']=='sales')!=(scope is not None)):
        raise server.ResponseError(403,'当前账号无法使用模块导航')
    listing=payload=={'nav':'list'}
    message=payload.get('message')
    if not listing and (set(payload)!={'nav','message'} or payload['nav']!='suggest'
                         or not isinstance(message,str) or not 1<=len(message.strip())<=160
                         or len(message)>160):
        raise server.ResponseError(400,'请提供一个模块名称或导航问题')
    with closing(server.connect()) as db:
        entries=catalog(db,user,env)
    if listing:
        actions,planned=[entry for entry,_ in entries],False
    else:
        actions,planned=_suggest(entries,message,user['id'],env['hexu.real_agent'][1])
    # A model response may race a change to an employee's grants. Discard it
    # before the caller's second session, CSRF and sales-scope validation.
    if actions:
        with closing(server.connect()) as db:
            current={entry['id']:entry for entry,_ in catalog(db,user,env)}
        if any(current.get(entry['id'])!=entry for entry in actions):
            raise server.ResponseError(403,'模块授权已变化，请重新查询')
        if not listing and '优质' in message and '首发' not in message:
            for entry in actions:
                if entry['id']=='ad-materials':
                    entry['route']['metric']='quality'
    answer=('可用功能' if listing else '选择入口后在原页面核对，尚未执行操作。') if actions else '没有匹配的可用入口。'
    return dict(answer=answer,runtime='deepseek-plan' if planned else 'erp-query',actions=actions)
