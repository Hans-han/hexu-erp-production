"""Read-only local CRM sales feed. Beijing calendar months, closed days only."""

import calendar, datetime as dt, json, time
from qa.jky_catalog_read import api,ROOT,store
import order_snapshot as snap
from qa import jky_month
CACHE=ROOT/'sales-history'
def window(today):
    m=(today.month-7)%12+1
    y=today.year-int(today.month<=6)
    return dt.date(y,m,min(today.day,calendar.monthrange(y,m)[1])),today-dt.timedelta(days=1)

def daypart(read,day,mode):
    start,end=str(day)+' 00:00:00',str(day)+' 23:59:59'
    dest=CACHE/(str(day)+'-'+str(mode)+'.json')
    if dest.is_file() and not dest.is_symlink() and not dest.stat().st_mode&0o077:
        return json.loads(dest.read_text())
    deliveries=[]
    seen=set()
    rows=[]
    cursor=''
    total=None
    for index in range(150):
        params=dict(startTradeTime=start,endTradeTime=end,fields=jky_month.FIELDS,pageIndex=index,pageSize=200,hasTotal=1,scrollId=cursor,isTableSwitch=mode)
        if mode==2:
            params.update(startCreated=start,endCreated=end)
            del params['startTradeTime'],params['endTradeTime']
        for attempt in range(4):
            try:
                resp=read(api.SALES,params)
                if str(resp.get('code'))=='200':break
                raise ValueError('响应码 '+str(resp.get('code')))
            except OSError:
                if attempt==3:raise
            time.sleep(2**attempt)
        r=resp['result']
        if r.get('noPrivilegeItem') or r.get('desensitizationItem'):raise ValueError('权限不完整')
        d=r['data']
        if mode==2 and d=={} and not index:break
        batch=d.get('trades')
        if batch is None and d.get('totalResults') in (0,'0'):batch=[]
        if not isinstance(batch,list):raise ValueError('缺少明细')
        if d.get('totalResults') is not None:
            if total is not None and total!=int(d['totalResults']):raise ValueError('数量变化')
            total=int(d['totalResults'])
        if len(batch)>200 or (total is not None and len(seen)+len(batch)>total):
            raise ValueError('分页超过声明总数')
        if total is None and len(batch)<200 and any(str(v.get('hasNext')).lower() in ('true','1') for v in (d,r)):
            raise ValueError('短页仍有后续数据')
        for order in batch:
            ref=str(order['tradeId'])
            if ref in seen or (mode==1 and not start<=order['tradeTime']<=end):raise ValueError('重复或跨期')
            seen.add(ref)
            if str(order.get('isDelete')).lower() not in ('false','0','否'):continue
            deliveries.append(jky_month.shipping(order))
            for x in jky_month.lines(order,ref,None):
                x.update(customer_code=snap._optional(order.get('customerCode')),channel_id=snap._optional(order.get('shopId')))
                rows.append(x)
        if len(seen)==total or (total is None and len(batch)<200):break
        cursor=d.get('scrollId')
        if not cursor or not batch:raise ValueError('分页未完成')
    else:raise ValueError('分页超限')
    part=dict(observed=str(snap._now()),rows=rows,deliveries=deliveries,count=len(seen),start=start,end=end,mode=mode)
    store(CACHE,dest.name,part)
    return part

