"""Five checks against the generated temporary ledger. No outbound delivery or listeners."""
import base64
import datetime as dt
from urllib.parse import urlencode
from qa.p0_wsgi import TestClient


def require(ok,message):
    if not ok:
        raise RuntimeError('专项验收失败 · '+message)


def check(employee_password, *, unified=False):
    cli=TestClient()
    cli.login()
    session=cli.call('/api/session')
    tables=session['trial_sheets']
    today=tables['day']
    sales='/api/sales-desk'
    content=base64.b64encode(tables['price'].encode()).decode()
    upload=dict(action='price_sheet_preview',format='csv',content=content)
    preview=cli.call(sales,upload)
    require(len(preview['items'])==2 and all(not item['issues'] and not item['registered']
            for item in preview['items']),'订单或归属依据')
    entries=[item['values'] for item in preview['items']]
    require(sum(r['qty']*r['sale'] for r in entries)==15600,'对下售价')
    cli.call(sales,dict(action='batch_sheet',version=preview['version'],rows=entries,
                         confirmed=True,confirm_variance=False,note='模拟客户价表'))
    again=cli.call(sales,upload)
    require(len(again['items'])==2 and all(item['registered'] and not item['issues']
            for item in again['items']),'核价回查')
    print('1  订单核价通过    两单共 156 元，再次导入均识别为已核价')

    path='/api/ad-monitor'
    url=path+'?kind=monitor&day='+today
    daily=cli.call(url)['rows']
    records={r['account_id']:r for r in daily}
    updates=[]
    for row in tables['ads'].splitlines()[1:]:
        day,account,name,cost,grant,paid,standard,sg,sp,ref=row.split('\t')
        account=account.lstrip("'")
        r=records[account]
        updates.append(dict(action='check_split',account_id=account,company_id=r['company_id'],
             customer=name,day=day,version=r['split_version'],reference=ref,cost_cents=int(cost.replace('.','')),
             grant=grant,non_grant=paid,standard=standard,standard_grant=sg,standard_non_grant=sp))
    body=dict(action='batch',rows=updates,confirmed=True)
    cli.call(path,body)
    cli.call(path,body,expected=409)
    verified=cli.call(url)['rows']
    keys=('total_cents','grant_cents','non_grant_cents','standard_cents','standard_grant_cents','standard_non_grant_cents')
    require(len({r['company_id'] for r in verified})==3 and
            [sum(row['latest'][k] for row in verified) for k in keys]==[3632200,3000,3629200,30000,1500,28500],
            '千川消耗及赠款分项')
    print('2  千川核对通过    三户全域 36,322 元，标准推广 300 元，分别核对赠款和非赠款，拦截重复补录')

    period=dict(start=today,end=today,q='SIM-0001',segment=0)
    report=cli.call(sales+'?view=report&'+urlencode(period))
    def bank(raw):
        return cli.call(sales,dict(action='bank_check',**period,version=report['version'],
                                   page_check=report['page_check'],format='paste',content=raw))
    raw=tables['bank']
    good=bank(raw)
    line,=good['lines']
    require(good['balanced']==1 and good['excluded']==0 and line['delta']==line['invoice_delta']==0
        and all(line[k]==7800 for k in ('sale','issued','received','bank','principal')),'销售、发票与到账不一致')
    wrong=bank(raw.replace('78.00','77.00'))
    duplicate=bank(raw+'\n'+raw.splitlines()[1])
    require(not wrong['balanced'] and duplicate['excluded']==2 and duplicate['total']==0,'银行差异及重复流水排除')
    print('3  票款核对通过    销售、销项、应收、银行和账面均为 78 元，金额异常与同号重复已识别')

    staff=next(r for r in cli.call('/api/staff')['rows'] if r['name']=='employee01')
    require('本地' in staff['account']['delivery']['label'],'飞书状态')
    employee=TestClient()
    employee.call('/api/login',dict(username='employee01',password=employee_password))
    if unified:
        current=employee.call('/api/session')
        require(current['role']=='admin' and current.get('unified_admin') and staff.get('unified_admin'), '员工实际管理员权限')
        for key in ('desk_access','desk_writes','can_write_products','can_plan_stock','can_manage_contracts'):
            require(current[key]==session[key], '业务权限不一致 '+key)
        require(bool(employee.call('/api/staff')['rows']), '账号管理')
    else:
        employee.call('/api/staff',expected=403)
    cli.call('/api/staff/status',dict(username='employee01',enabled=False,expected_version=staff['version']))
    require(not employee.call('/api/session')['authenticated'],'停用会话')
    mode='员工与管理员权限相同' if unified else '按预设岗位验证员工无账号管理权限'
    print('4  员工权限通过    '+mode+'，停用后原会话立即失效，飞书显示仅本地演练')

    from jky_renewal import preflight, BJ
    plan=cli.call('/api/integrations')['renewal_plan']
    now=dt.datetime.now(BJ)
    future=str(now.date()+dt.timedelta(days=60))
    items=[]
    for row in plan['channels']:
        key=row['channel']
        proposal=future if key=='retail' else future+' 23:59:59'
        items.append(dict(channel=key,previous=row['deadline'].get('until'),
                     task_until=proposal,web_until=proposal))
    parsed=preflight(dict(version=1,checked_at=plan['checked_at'],items=items),now.replace(tzinfo=None),compare=True)
    require(set(parsed)=={'stock','jackyun','supplier','retail','settlement'},'吉客云续采配置')
    print('5  续采预检通过    已比较五项模拟任务参数，无外部任务变更')
