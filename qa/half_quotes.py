"""Refresh the known quote creation days plus the rolling six-month window."""
from qa.half_sales import daypart,api,CACHE,ROOT,snap,dt,store,json
from qa.jky_catalog_read import quotes,QUOTE
def update(read,first,last):
    def by_creation(method,p):
        if method!=QUOTE:raise ValueError('只读报价')
        p['gmtCreateBegin']=p.pop('expirydateBegin')
        p['gmtCreateEnd']=p.pop('expirydateEnd')
        return read(method,p)
    days=set()
    prior=ROOT/'quote-web.json'
    if prior.is_file() and not prior.is_symlink():
        for q in json.loads(prior.read_text())['quotes']:
            day=dt.datetime.strptime(q['客户报价单号'][2:10],'%Y%m%d').date()
            if day<first:days.add(day)
    docs={}
    windows=[]
    for day in sorted(days):
        quotes(by_creation,docs,windows,'gmtCreateBegin',day)
    day=first
    while day<=last+dt.timedelta(days=1):
        end=min(day+dt.timedelta(days=6),last+dt.timedelta(days=1))
        def week(method,p):
            p['expirydateEnd']=str(end)+' 23:59:59'
            return by_creation(method,p)
        quotes(week,docs,windows,'gmtCreateBegin',day)
        windows[-1][-1]=str(end)
        day=end+dt.timedelta(days=1)
    print('quotes',len(docs),sum(x['quotationStatusExplain']=='已生效' for x in docs.values()),flush=True)
    store(CACHE,'quotes.api',dict(observed=str(snap._now()),rows=list(docs.values()),windows=windows))
def archives(read,first,last):
    def check(day):
        start=str(day)+' 00:00:00'
        end=str(min(last,day+dt.timedelta(days=6)))+' 23:59:59'
        p=dict(pageIndex=0,pageSize=1,fields='tradeNo,tradeTime,scrollId',scrollId='',hasTotal=1,isTableSwitch=2,startCreated=start,endCreated=end)
        reply=read(api.SALES,p)
        r=reply.get('result') or {}
        if str(reply.get('code'))!='200' or 'data' not in r or r.get('desensitizationItem') or r.get('noPrivilegeItem'):
            raise ValueError(str(reply.get('msg'))[:90])
        return [start,end,bool(r['data'] and r['data'].get('trades'))]
    checks=[check(first+dt.timedelta(days=i)) for i in range(0,(last-first).days+1,7)]
    print('归档有记录的建单周',sum(x[2] for x in checks),len(checks),flush=True)
    for start,end,present in checks:
        if not present:continue
        day=dt.date.fromisoformat(start[:10])
        while day<=dt.date.fromisoformat(end[:10]):
            daypart(read,day,2)
            day+=dt.timedelta(days=1)
    store(CACHE,'archive.api',dict(checks=checks,observed=str(snap._now())))
