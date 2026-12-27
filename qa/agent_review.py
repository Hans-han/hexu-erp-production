"""Chat bridge for the same scoped local queue. A conversation never writes tickets or invoices."""
from contextlib import closing
import os
import re
import unicodedata

import full_runtime
import server
from qa import auto_review

_TRIGGER = re.compile(r'自动校对|自动匹配|整单校对|异常分配|异常派单|分配异常|异常订单|订单异常|我的异常|'
                      r'未分配订单|待分配订单|待复核订单|可送审订单|(?:几|多少)单.{0,8}(?:推给财务|送审)|'
                      r'订单.{0,6}匹配率|销售派单|待处理异常')
_DENIED = re.compile(r'回写|转账|自动开票|确认开票|删除|驳回|批准|直接开票|审批通过|密钥|密码|撤回|作废|免票|改价|修改|群发|支付')
_SENSITIVE = re.compile(r'供货|供方|结算|进货|成本|毛利|利润|别人的|其他销售|全公司|所有销售|其他人|财务|送审|进项|cost|profit|margin',re.I)


def intent(text):
    if not isinstance(text,str) or not 1<=len(text)<=160:
        return None
    query = re.sub(r'[\W_]+','',unicodedata.normalize('NFKC',text))
    if not _TRIGGER.search(query):
        return None
    if _DENIED.search(query):
        raise server.ResponseError(400,'可查询自动校对结果。审核、改价等操作请到对应模块确认。')
    if re.search(r'今天|今日|昨天|昨日|本周|本月|上月|季度|品牌|某客户|店铺|这批|这组|刚才|[0-9]',
                 re.sub(r'(?:近|过去)30天','',query)):
        raise server.ResponseError(400,'自动校对按最近 30 天下单的完单统计。请打开自动校对，按单号或商品查找。')
    if '未分配' in query or '待分配' in query:
        return 'unassigned'
    if '待复核' in query:
        return 'review'
    if re.search('送审|推给财务',query):
        return 'ready'
    if re.search('派单|分配|已分派',query):
        return 'dispatch'
    if '异常' in query:
        return 'exception'
    return 'all'


def authorize(path,auth,text,mode):
    who,scope=auth
    if (full_runtime.enabled() or os.getenv('ERP_LOCAL_CONTEXT')!='acceptance'
            or mode not in ('all','dispatch','review','ready','exception','unassigned')
            or (scope is None)!=(who['role']=='admin')):
        raise server.ResponseError(403,'当前账号没有自动校对权限')
    normalized = re.sub(r'[\W_]+','',unicodedata.normalize('NFKC',text))
    if scope is not None and (_SENSITIVE.search(normalized) or mode in ('dispatch','ready','unassigned')):
        raise server.ResponseError(403,'销售仅可查询本人负责的异常任务')
    try:
        with closing(server.connect()) as db:
            auto_review._local(db,path)
            auto_review._access(db,who)
    except PermissionError:
        raise server.ResponseError(403,'当前账号没有订单校对权限') from None


def report(path,auth,text,mode):
    authorize(path,auth,text,mode)
    try:
        data=auto_review.report(path,auth[0])
    except PermissionError:
        raise server.ResponseError(403,'订单授权已变更，请重新查询') from None
    s=data['stats']
    admin=data['admin']
    def action(view,label,hint):
        return dict(id='auto-review-'+view, label=label, group='订单',mode='workflow',
                    route=dict(page='auto-review',filter=view),hint=hint)
    if admin:
        rate=f"{s['matched']/s['orders']:.2%}" if s['orders'] else '暂无样本'
        answer=(f"已校对 {s['orders']:,} 单，整单自动匹配 {s['matched']:,} 单（{rate}），"
                f"可新送审 {s['sendable']:,} 单。异常 {s['exception']:,} 单，销售已分配 {s['assigned']:,} 单，"
                f"待主管确认 {s['unassigned']:,} 单，待复核 {s['review']:,} 单。")
        actions=[action('exception','查看异常订单','按缺项筛选，打开原单核对'),
                 action('unassigned','待分配','核对负责人、个人账号和平台范围'),
                 action('ready','查看可送审整单','勾选后再次核验，确认才进本地财务待审')]
        if mode=='review':
            actions.insert(0,action('review','处理待复核','核对销售补充后仍未通过的订单'))
        if mode=='ready':
            actions.insert(0,actions.pop())
        if mode in ('dispatch','unassigned'):
            actions.insert(0,actions.pop(1))
        if mode=='dispatch':
            answer+=' 在下方确认重新校对并分配，缺少唯一归属的订单仍由主管处理。'
        else:
            answer+=' 本次只查询，未提交。'
        items=data['assignment_reasons'] if mode in ('dispatch','unassigned') else data['reasons'] if mode=='exception' else data['metrics']
        title='待分配原因' if mode in ('dispatch','unassigned') else '异常原因' if mode=='exception' else '整单校对结果'
    else:
        answer=f"分给你的异常有 {s['orders']:,} 单，待主管复核 {s['review']:,} 单。"
        actions=[action('review' if mode=='review' else 'all','我的异常','核对原单后可提交复核')]
        items=data['reasons']
        title='我的异常原因'
    if data['stale']:
        answer+=' 原单快照已过期，需更新后再分配或送审。'
    rows=[[i['label'],i['count']] for i in items]
    card=dict(kind='jky',title=title,columns=['项目','整单数'],rows=rows,
              source=f"{data['start']} 至 {data['end']} · 完单非赠品 · 各项可重叠")
    if rows:
        card['chart']=dict(kind='bar',label='订单数（单）',
                    points=[dict(label=r[0],value=r[1]) for r in rows],default=bool(re.search('图|趋势',text)))
    return dict(answer=answer,card=card,actions=actions,can_dispatch=admin and mode=='dispatch' and not data['stale'])


def selection(path,auth,payload,*,save=True):
    from qa import agent_brand
    from qa.assistant_history import history
    authorize(path,auth,'','all')
    if set(payload)!={'batch','ref','proof'} or payload['batch']!='review':
        raise server.ResponseError(400,'请选择原订单明细报表')
    chosen=set(agent_brand.report_selection(path,auth,payload))
    try:
        data=auto_review.report(path,auth[0],chosen=chosen)
    except PermissionError:
        raise server.ResponseError(403,'订单授权已变更，请重新查询') from None
    s=data['stats']
    scope='完整订单' if data['admin'] else '本人已分派的异常整单'
    answer=f"仅校对表内 {len(chosen)} 行，纳入{scope} {s['orders']} 单。"
    if data['admin']:
        answer+=f"自动匹配 {s['matched']} 单，可新送审 {s['sendable']} 单，异常 {s['exception']} 单。"
    if len(chosen)>s['lines']:
        answer+=f"另有 {len(chosen)-s['lines']} 行不在校对范围或整单不齐，未纳入。"
    if data['stale']:
        answer+='原单快照已过期，请先更新。'
    answer+='本次仅预览，未分配或提交。'
    labels={'ready':'可送审','exception':'待补充','submitted':'已送审','exempt':'免票'}
    rows=[]
    actions=[]
    for r in sorted(data['rows'],key=lambda r:not r['sendable']):
        no=r['order_no']
        label='待复核' if r['progress']=='review' else labels[r['state']]
        rows.append([no,r['lines'],label,'、'.join(r['reasons']) or '—'])
        if len(actions)<3:
            actions.append(dict(id='review-'+str(len(actions)),label='核对 '+no,group='订单',
                mode='workflow',route=dict(page='auto-review',q=no,exact=True,filter='all'),
                hint='按单号查找，工作台顶部为近 30 天汇总'))
    if save:
        history(auth,'save',entry=dict(text='校对这批订单',auto_batch=payload))
    card=dict(kind='jky',title='本批整单校对',columns=['吉客云单号','商品行','状态','待处理'],
              rows=rows,source=f"{data['start']} 至 {data['end']} · 限本次明细 · 完单非赠品")
    return dict(answer=answer,card=card,actions=actions,runtime='erp-query')


def respond(path,auth,payload,mode,proxy,verify):
    from agent_pilot_runtime import MODEL_ID, MODEL_VERSION
    from qa import jky_assistant
    from qa.assistant_history import history
    if set(payload)-{'message','brief','ref'} or payload.get('ref','')!='':
        raise server.ResponseError(400,'自动校对按近 30 天完单统计，请单独提问')
    text=payload['message']
    authorize(path,auth,text,mode)
    live=os.getenv('ERP_LOCAL_DEEPSEEK')=='1' and not jky_assistant.local_rules()
    if live:
        try:
            jky_assistant.verify_view('auto_review' if auth[1] is None else 'my_exceptions',proxy,auth[0]['id'])
        except server.ResponseError as e:
            if e.status!=503:
                raise
            live=False
    verify()
    result=report(path,auth,text,mode)
    verify()
    if live:
        result.update(runtime='harness-real',model=MODEL_ID,model_version=MODEL_VERSION)
    else:
        result.update(runtime='erp-query',model='ERP',model_version='1')
        result['answer']+=' 本次由本地规则核对。'
    history(auth,'save',entry=dict(text=text,auto_review=mode))
    return result

