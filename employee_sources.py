"""Explicit individual session only, opt-in CLI and MCP stdio over existing ERP GET routes.

This tool never grants a machine account access to an employee desk. No arbitrary
URLs, request bodies, API tokens, or credentials can be supplied through MCP.
"""
import argparse
import datetime as dt
import json
import os
import re
import sys

from erp_cli import Client
from erp_sources import FAILURES, VERSION, dump, require
from source_access import valid_day

MONITOR = '/api/ad-monitor'
COLLECTION = '/api/collection-desk'
TOOLS = {
    'my_receivables': ('查询本人已认领、指定客户的应收和到期状态。', ('client',), 25),
    'account_alert': ('查询指定千川单户在北京指定日的余额预警，按此前七天计算。', ('account','day'), 0),
    'account_splits': ('管理员查询指定千川单户在到账日的分账金额，限本账户。', ('account','day'), 50),
}
PROPS = {
    'day':dict(type='string',format='date',description='北京业务日期 YYYY-MM-DD'),
    'account':dict(type='string',pattern='^[1-9][0-9]{0,30}$',description='已允许的完整千川账户 ID'),
    'client':dict(type='string',minLength=1,maxLength=120,description='已允许的完整客户名'),
    'offset':dict(type='integer',minimum=0,maximum=1000000,description='上页返回的 next_offset'),
}
NOTE = '仅查询本人的授权范围。金额单位为分。未匹配、数据缺失和待核对均不能当零，分账登记不证明充值或核销。'
UNAVAILABLE = '无法读取，请核对个人会话、岗位授权、查询范围及数据状态。'


def catalog(names):
    tools=[]
    for name,(description,required,size) in TOOLS.items():
        if name in names:
            fields=required+(('offset',) if size else ())
            schema=dict(type='object',additionalProperties=False,required=list(required),
                        properties={k:PROPS[k] for k in fields})
            tools.append(dict(name=name,description=description,inputSchema=schema,annotations=dict(
                readOnlyHint=True,destructiveHint=False,openWorldHint=False)))
    return tools


def _allowed(value):
    values=json.loads(value)
    require(type(values) is list and 0<len(values)<=200)
    require(all(type(s) is str and 0<len(s)<=120 and s.strip()==s and s.isprintable() and s!='*' for s in values))
    return frozenset(values)


def configuration():
    tools=frozenset(os.getenv('ERP_EMPLOYEE_TOOLS','').split(','))
    require(tools and tools<=TOOLS.keys())
    accounts=clients=frozenset()
    if tools & {'account_alert','account_splits'}:
        accounts=_allowed(os.environ['ERP_EMPLOYEE_ACCOUNTS'])
        require(all(re.fullmatch(PROPS['account']['pattern'],v) for v in accounts))
    if 'my_receivables' in tools:
        clients=_allowed(os.environ['ERP_EMPLOYEE_CLIENTS'])
    user=os.environ['ERP_EMPLOYEE_USER']
    require(user.strip()==user and user.isprintable() and user.casefold() not in ('','preview'))
    require(all(user.casefold()!=os.getenv(k,'').strip().casefold() for k in
                ('ERP_AI_READER','ERP_SOURCE_USER','ERP_FEISHU_ERP_USER','ERP_MCP_USER')))
    return tools,accounts,clients,user


def validate(config,name,args):
    tools,accounts,clients,_=config
    require(type(name) is str and name in tools and type(args) is dict)
    _,required,size=TOOLS[name]
    require(set(required)<=args.keys()<=set(required)|({'offset'} if size else set()))
    if size:
        offset=args.get('offset',0)
        require(type(offset) is int and 0<=offset<=1000000 and offset%size==0)
    if 'account' in required:
        require(type(args['account']) is str and args['account'] in accounts and valid_day(args['day']))
    else:
        require(type(args['client']) is str and args['client'] in clients)


def _rights(client,config,token):
    tools,_,_,user=config
    actor=client.request('/api/session')
    require(actor['authenticated'] is True and actor['demo'] is False and actor['username']==user and
            actor['ad_scoped'] is False and actor['ai_reader'] is False and user.casefold()!='preview' and
            type(token) is str and token and actor['csrf']==token and valid_day(actor['today']))
    access=actor['desk_access']
    role=actor['role']
    require(type(access) is list and role in ('admin','finance','editor','operations','viewer'))
    allowed=set()
    if COLLECTION in access and role!='viewer':
        allowed.add('my_receivables')
    if MONITOR in access and actor['agent_feed'] is True and role in ('admin','viewer'):
        allowed.add('account_alert')
        if role=='admin' and COLLECTION in access:
            allowed.add('account_splits')
    return allowed & tools, actor['today']


def _money(value,positive=False):
    require(type(value) is int and (1 if positive else 0)<=value<2**53)
    return value


def _alert(data,account,day):
    require(data['day']==day and data['summary']['kind']=='monitor' and type(data['rows']) is list)
    date=dt.date.fromisoformat(day)
    require(data['summary']['start']==(date-dt.timedelta(days=7)).isoformat() and
            data['summary']['end']==(date-dt.timedelta(days=1)).isoformat())
    hits=[r for r in data['rows'] if r['account_id']==account]
    require(len(hits)<=1)
    if not hits:
        return dict(day=day,state='missing',alert=None)
    r=hits[0]
    state=r['status']
    require(state in ('核对归属','缺日报','缺单户余额','余额过期','不足两日','近七日无消耗','余额充足'))
    if state in ('核对归属','缺日报','缺单户余额','余额过期'):
        require(r['alert'] is None)
        return dict(day=day,state=state,alert=None)
    require(r['fresh'] is True and r['mismatch'] is False and r['changed'] is False and r['reported_days']==7)
    total,cash=_money(r['total_cents']),_money(r['balance_cents'])
    warning=cash*7<total*2
    require(r['alert'] is warning and state==('不足两日' if warning else ('近七日无消耗' if not total else '余额充足')))
    require(r['balance_source'] in ('方舟补录','千川账户余额接口'))
    stamp=dt.datetime.strptime(r['observed_at'],'%Y-%m-%d %H:%M')
    require(stamp.date()==date and stamp.strftime('%Y-%m-%d %H:%M')==r['observed_at'])
    return dict(day=day,state=state,alert=warning,balance_cents=cash,observed_at=r['observed_at'],
                balance_source=r['balance_source'],avg_cents=(total+3)//7,threshold_cents=(total*2+3)//7)


def _page(data,offset,key,size):
    total=data['total']
    require(type(total) is int and 0<=total<=1000000 and data['offset']==offset and
            type(data[key]) is list and len(data[key])==max(0,min(size,total-offset)))
    return dict(total=total,offset=offset,next_offset=offset+size if total>offset+size else None,rows=[])


def _mine(data,client,offset):
    require(data['access']['sales'] is True and valid_day(data['today']))
    result=_page(data,offset,'rows',25)
    result['day']=data['today']
    for row in data['rows']:
        require(row['client']==client and row['mine'] is True and row['origin'] in ('ERP','吉客云','销售对账'))
        require(row['due'] is None or valid_day(row['due']))
        status=row['status']
        if row['active'] is True:
            require(status in ('未设账期','已逾期','今日到期','临近到期','未到期'))
            balance=_money(row['balance'],True)
        else:
            require(row['tracking'] is True and status=='需复核')
            balance=None
        result['rows'].append(dict(source=row['origin'],due=row['due'],state=status,balance_cents=balance))
    return result


def _splits(data,account,day,offset):
    require(data['date']==data['history_day']==day and data['access']['split'] is True)
    result=_page(data,offset,'history',50)
    result['day']=day
    for proof in data['history']:
        lines=proof['lines']
        require(proof['paid_on']==day and type(lines) is list and 1<=len(lines)<=25)
        require(sum(_money(line['amount'],True) for line in lines)==_money(proof['amount'],True))
        hits=[line['amount'] for line in lines if line['account']==account]
        require(len(hits)==1)
        result['rows'].append(dict(allocated_cents=hits[0]))
    return result


def query(client,config,token,name,args):
    validate(config,name,args)
    allowed,today=_rights(client,config,token)
    require(name in allowed and args.get('day',today)<=today)
    def get(path,**params):
        data=client.request(path,query=params,headers={'X-CSRF-Token':token})
        require(data['today']==today)
        return data
    offset=args.get('offset',0)
    if name=='my_receivables':
        customer=args['client']
        data=get(COLLECTION,client=customer,filter='mine',offset=offset)
        safe=_mine(data,customer,offset)
    else:
        day,account=args['day'],args['account']
        if name=='account_alert':
            safe=_alert(get(MONITOR,kind='monitor',day=day),account,day)
        else:
            data=get(COLLECTION,view='split',date=day,history_day=day,account=account,offset=offset)
            safe=_splits(data,account,day,offset)
    return dict(tool=name,note=NOTE,**safe)


def rpc(message,client,config,token):
    if type(message) is not dict or message.get('jsonrpc')!='2.0' or type(message.get('method')) is not str:
        return dict(jsonrpc='2.0',id=None,error=dict(code=-32600,message='无效请求'))
    if 'id' not in message:
        return None
    request_id=message['id']
    if type(request_id) not in (int,str):
        return dict(jsonrpc='2.0',id=None,error=dict(code=-32600,message='无效请求编号'))
    reply=dict(jsonrpc='2.0',id=request_id)
    method,params=message['method'],message.get('params',{})
    if type(params) is not dict:
        return dict(reply,error=dict(code=-32602,message='无效参数'))
    try:
        if method=='initialize':
            result=dict(protocolVersion=VERSION,capabilities={'tools':{'listChanged':False}},
                        serverInfo=dict(name='hexu-employee-read',version='1.0.0'),instructions=NOTE)
        elif method=='ping':
            result={}
        elif method=='tools/list':
            result=dict(tools=catalog(_rights(client,config,token)[0]))
        elif method=='tools/call':
            if set(params)-{'name','arguments','_meta'}:
                return dict(reply,error=dict(code=-32602,message='无效参数'))
            data=query(client,config,token,params['name'],params['arguments'])
            result=dict(structuredContent=data,content=[dict(type='text',text=dump(data))])
        else:
            return dict(reply,error=dict(code=-32601,message='不支持的方法'))
    except FAILURES:
        return dict(reply,error=dict(code=-32602,message=UNAVAILABLE))
    return dict(reply,result=result)


def _unique(pairs):
    obj=dict(pairs)
    require(len(obj)==len(pairs))
    return obj


def stdio(client,config,token):
    while True:
        line=sys.stdin.readline(8193)
        if not line:
            return
        try:
            if len(line)>8192:
                while line and not line.endswith('\n'):
                    line=sys.stdin.readline(8193)
                raise ValueError
            result=rpc(json.loads(line,object_pairs_hook=_unique),client,config,token)
            if result is not None:
                print(dump(result),flush=True)
        except (ValueError, RecursionError):
            print(dump(dict(jsonrpc='2.0',id=None,error=dict(code=-32700,message='无效请求'))),flush=True)


def main(argv=None):
    parser=argparse.ArgumentParser(description='禾序 ERP 员工个人只读查询，默认关闭。')
    sub=parser.add_subparsers(dest='cmd',required=True)
    sub.add_parser('catalog',help='离线查看工具说明，不登录')
    sub.add_parser('stdio',help='仅本机标准输入输出，不监听端口')
    for name,(desc,required,size) in TOOLS.items():
        cmd=sub.add_parser(name,help=desc)
        for field in required:
            cmd.add_argument('--'+field,required=True)
        if size:
            cmd.add_argument('--offset',type=int,default=0)
    args=vars(parser.parse_args(argv))
    name=args.pop('cmd')
    if name=='catalog':
        print(dump(catalog(TOOLS)))
        return 0
    try:
        config=configuration()
        if name!='stdio':
            validate(config,name,args)
        password=os.environ['ERP_EMPLOYEE_PASSWORD']
        require(password.strip())
        client=Client(os.environ['ERP_URL'])
        with client.session(config[3],password=password) as receipt:
            token=receipt['csrf']
            if name=='stdio':
                require(_rights(client,config,token)[0])
                stdio(client,config,token)
            else:
                print(dump(query(client,config,token,name,args)))
        return 0
    except FAILURES:
        print(UNAVAILABLE,file=sys.stderr)
        return 1


if __name__=='__main__':
    sys.exit(main())
