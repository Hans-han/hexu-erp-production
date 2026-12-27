"""Local-only quota, incremental inventory, financial checks and missing-day planner."""
import argparse
from contextlib import closing
from datetime import date,timedelta
from pathlib import Path
import http.client
import tempfile
import time
import jky_financial as fin
import fcntl
import json
import os
import sqlite3
import subprocess
import jackyun_api as api
from jky_local_catalog import ROOT, STOCK, store
import inventory_catalog as inv
import order_snapshot as snap
from qa import jky_budget as meter, jky_full_stock as stock, local_jky_finance as finance
from qa import local_match, local_wms

def stock_delta(root,fetch):
    path=root/'stock.json'
    old=stock._read(path)
    baseline=stock._stock(old)
    start=snap.date_time(old['end'])
    end=min(start+timedelta(hours=23),snap._now()-timedelta(minutes=2))
    if end<=start:return 0
    keys={inv.dimension(r):r for r in old['rows']}
    owner=baseline['rows'][0]['ownerId']
    changed=set()
    total=None
    for i in range(inv.MAX_PAGES):
        reply=fetch(dict(gmtModifiedStart=str(start-timedelta(minutes=2)),gmtModifiedEnd=str(end),
                         pageIndex=i,pageSize=100))
        result=reply['result']
        data=result['data']
        rows=data['goodsStockQuantity']
        if str(reply.get('code'))!='200' or type(rows)!=list or len(rows)>100:
            raise ValueError('库存响应不完整')
        for block in (data,result):
            if block.get('desensitizationItem') or block.get('noPrivilegeItem'):raise ValueError('库存权限不足')
            n=block.get('totalResults')
            if n is not None:
                if total is not None and total!=int(n):raise ValueError('库存总量改变')
                total=int(n)
        for source in rows:
            r=inv.normalize(source)
            key=inv.dimension(r)
            if key in changed or r['ownerId']!=owner or r['useQuantity'] is None:
                raise ValueError('库存维度重复、货主变更或缺数')
            if key in keys and any(keys[key].get(k) and keys[key][k]!=r.get(k) for k in ('unitName','goodsNo','skuBarcode')):
                raise ValueError('库存单位或商品标识变更')
            changed.add(key)
            # Read-only reconciliation fields. Neither is a verified pending
            # sales count or a promise to deliver before a given date.
            if source.get('purchasingQuantity') is not None:
                r['purchasingQuantity']=inv._optional_quantity(source['purchasingQuantity'])
            keys[key]={k:r[k] for k in (*STOCK,'warehouseName','warehouseId','currentQuantity','lockedQuantity',
                                       'useQuantity','purchasingQuantity','reserveQuantity') if k in r}
        more=any(str(b.get('hasNext')).lower() in ('1','true') for b in (result,data))
        if total is not None and (len(changed)>total or total>inv.MAX_ITEMS):raise ValueError('库存分页异常')
        if total==len(changed) and not more:break
        if len(rows)<100:
            if more or total is not None:raise ValueError('库存短页，保留旧快照')
            break
    else:raise ValueError('库存尚未读完，保留旧快照')
    new=dict(end=str(end),rows=list(keys.values()))
    stock._stock(new)
    if len(keys)>inv.MAX_ITEMS or stock._read(path)!=old:raise ValueError('库存快照冲突')
    store(root,path.name,new)
    return len(changed)

def ranges(days):
    result=[]
    for d in sorted(map(date.fromisoformat,days)):
        if not result or d!=result[-1][1]+timedelta(days=1) or (d-result[-1][0]).days>=29:
            result.append([d,d])
        else:result[-1][1]=d
    return [[str(a),str(b)] for a,b in result]

def report(root):
    path=root/'orders-partial.sqlite3'
    with closing(sqlite3.connect(path.as_uri()+'?mode=ro',uri=True)) as db:
        days,expected,missing=db.execute('select days,expected,missing from coverage').fetchone()
        orders,lines=db.execute('select count(distinct order_no),count(*) from lines').fetchone()
    with local_wms._open(path) as idx:tracking=idx.summary['tracking_known']
    result=local_match.read(path,{})
    stamp=stock._read(root/'stock.json')['end']
    return dict(budget=meter.budget(root),days=days,expected=expected,orders=orders,lines=lines,
                excluded=result.get('excluded_count',0),tracking=tracking,export_windows=ranges(json.loads(missing)),stock=stamp,
                stale=snap._now()-snap.date_time(stamp)>timedelta(hours=4),
                reconciliation=result['counts'],due=result.get('due_known'),reasons=result.get('reasons'),
                sources={k:(v['state'],v.get('total'),v.get('sync_error')) for k,v in result['sources'].items()})

class WindowStop(Exception):
    """Only constant, safe-to-print diagnostic text."""

def _keychain():
    raw=subprocess.run(['/usr/bin/security','find-generic-password','-s','com.hexu.erp.jackyun.readonly','-a','Test erp','-w'],capture_output=True,timeout=300,check=True)
    return json.loads(raw.stdout)

def _window_files(root):
    result={}
    for name in (finance.CONFIG,finance.LINKS,finance.SETTLEMENTS,finance.HISTORY):
        path=root/name
        if path.exists() or path.is_symlink():
            local_match._file(path)
            result[name]=fin._read_json(path)
    return result

def _publish_window(root,stage,before):
    # New links carry a digest of the complete new sales source. Make that
    # source visible last, so readers never apply them to the old sales rows.
    written=[]
    try:
        for name in (finance.LINKS,finance.SETTLEMENTS,finance.HISTORY):
            if _window_files(root)!=before:
                raise WindowStop('采集期间本地快照发生变化，已停止替换')
            doc=fin._read_json(stage/name)
            os.replace(stage/name,root/name)
            written.append((name,before.get(name)))
            before[name]=doc
    except BaseException:
        for name,old in reversed(written):
            target=root/name
            if fin._read_json(target)!=before[name]:continue
            if old is None:target.unlink()
            else:fin._write(target,lambda _:old,mode=0o600)
        raise

def finance_window(root,start,end):
    """Collect only the AR/settlement chain; leave unrelated sources intact."""
    if os.environ.get('ERP_FULL_SUITE')=='1':raise WindowStop('仅限本地验收')
    finance._private(root)
    try:
        left,right=date.fromisoformat(start),date.fromisoformat(end)
        if str(left)!=start or str(right)!=end:raise ValueError
        start,end=start+' 00:00:00',end+' 23:59:59'
        fin._window('sales',start,end,fin._now())
    except (TypeError,ValueError):
        raise WindowStop('请指定不超过 31 天的完整历史日，格式 YYYY-MM-DD') from None
    before=_window_files(root)
    old=before.get(finance.HISTORY)
    if finance.HISTORY in before:
        fin._require(fin._validate(old)['format']==fin.LIVE)
    # A date-window refresh is for filling gaps, not replacing evidence.
    if (old and old['sources'].get('sales',{}).get('rows') or
        before.get(finance.LINKS,{}).get('rows') or
        before.get(finance.SETTLEMENTS,{}).get('rows')):
        raise WindowStop('本地已有财务或结算凭证，已停止替换')
    if finance.SETTLEMENTS in before:local_match._settlements(root)
    if finance.CONFIG in before:fin._current(before[finance.CONFIG],fin._now())
    scope=before.get(finance.CONFIG) or (old and old['scope'])
    if scope:
        fin._require(not old or old['scope']==scope)
    minimum=2*((right-left).days//7+1)+1+int(not scope)
    if meter.budget(root)['available']<minimum:
        raise WindowStop('本日剩余采集预算不足，未读取凭证')
    # Verify the same hostname and TLS trust chain as the API client.
    # No credential, HTTP request or quota is used for this handshake.
    try:
        with closing(api.gateway(6)) as check:
            check.connect()
    except (OSError,http.client.HTTPException):
        raise WindowStop('吉客云网络或证书不可用，未读取钥匙串') from None
    try:
        app=_keychain()
    except (OSError,subprocess.SubprocessError,ValueError):
        raise WindowStop('未能读取本机吉客云只读授权') from None
    calls=0
    links=[]
    def read(method,params):
        nonlocal calls
        if calls:time.sleep(0.35)
        calls+=1
        payload=api.call(method,params,app,timeout=25)
        if method!=api.SETTLEMENT:
            rows,meta,_=fin._response_rows(payload)
            fin._require(not any(x.get('noPrivilegeItem') or x.get('desensitizationItem') for x in rows+meta))
            if method==fin.METHODS['sales']:
                if any(str(m.get(k,'')).lower() in ('1','true') for m in meta for k in ('hasMore','hasNext')):
                    total=fin._page_field(meta,'total','totalResults')
                    size=fin._page_field(meta,'pageSize') or params['pageSize']
                    fin._require(len(rows)==size and (total is None or total>(params['pageIndex']+1)*size))
                links.extend(dict(bill_no=r['billNum'],source_bill_no=r['sourceBillNum'])
                             for r in rows if finance._reference(r.get('sourceBillNum')))
        return payload
    with tempfile.TemporaryDirectory(prefix='.finance-window-',dir=root) as tmp,api.local_budget(meter,root):
        stage=Path(tmp)
        bounded=fin._bounded_fetch(read)
        if not scope:scope=finance._scope(stage,bounded)
        observed=fin._now()
        company,plans=fin._requests(dict(companyId=scope['companyId'],sources={
            'sales':dict(start=start,end=end,billSource=scope['sales'])}),observed)
        prior=before.get(finance.SETTLEMENTS)
        fin._require(not prior or prior['company']==company)
        sales=fin._collect_one('sales',company,plans['sales'],bounded)
        sales['observed_at']=observed.strftime(fin.TIME)
        n=finance._settlements(stage,company,start,end,read)
        if type(n) is not int:
            raise WindowStop({'upstream':'吉客云结算查询失败','pending':'结算查询达到本轮调用上限'}.get(n,'结算分页或主体校验失败'))
        stats=dict(calls=calls,sales=len(sales['rows']),settlements=n,links=len(links),published=False)
        if not n or not sales['rows'] or not links:
            return dict(stats,reason='未取得完整财务与结算关联，保留原快照')
        doc=old.copy() if old else dict(format=fin.LIVE,scope=scope,sources={},
                                        failures=dict.fromkeys(fin.KINDS-{'sales'},'pending'))
        doc.update(attempted_at=fin._now().strftime(fin.TIME),sources=dict(doc['sources'],sales=sales),
                   failures={k:v for k,v in doc['failures'].items() if k!='sales'})
        if 'attempts' in doc:doc['attempts']=dict(doc['attempts'],sales=sales['observed_at'])
        fin._write(stage/finance.HISTORY,lambda _:fin._validate(doc),mode=0o600)
        fin._write(stage/finance.LINKS,lambda _:dict(sales_digest=finance._sales_key(doc),rows=links),mode=0o600)
        _,by_order,by_settlement=local_match._evidence(stage)
        stats['linked_orders']=sum(any(any(b['bill_type']==fin.SALES_RECEIVABLE
            for b in by_settlement.get(item['settle_no'],())) for item in docs) for docs in by_order.values())
        if not stats['linked_orders']:
            return dict(stats,reason='未找到订单、结算单和应收单的明确关联，保留原快照')
        _publish_window(root,stage,before)
        return dict(stats,published=True)

def refresh(root,job):
    if not meter.budget(root)['available']:raise meter.Exhausted('已停采，未访问钥匙串或网络')
    app=_keychain()
    if job=='stock':
        return stock_delta(root,lambda p:api.call(api.STOCK,p,app,timeout=25))
    if job=='finance':
        yesterday=snap._now().date()-timedelta(days=1)
        return finance.collect(app,root,str(yesterday-timedelta(days=29))+' 00:00:00',str(yesterday)+' 23:59:59')
    raise ValueError

def main():
    if os.environ.get('ERP_FULL_SUITE')=='1':raise SystemExit('仅允许本地验收')
    os.environ['ERP_LOCAL_CONTEXT']='acceptance'
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('job',choices=['status','stock','finance','finance-window'],nargs='?',default='status')
    parser.add_argument('--used',type=int,help='吉客云当日总调用数，仅上调本地计数')
    parser.add_argument('--start',help='财务窗口起始日（含）')
    parser.add_argument('--end',help='财务窗口结束日（含）')
    args=parser.parse_args()
    if args.job=='finance-window':
        if not args.start or not args.end:parser.error('finance-window 需要 --start 和 --end')
        try:
            finance._private(ROOT)
            if args.used is not None:meter.budget(ROOT,action='sync',floor=args.used)
            with open(ROOT/'.local-sync.lock','a',opener=lambda p,f:os.open(p,f|os.O_NOFOLLOW,0o600)) as lock:
                fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
                result=finance_window(ROOT,args.start,args.end)
        except WindowStop as exc:parser.exit(1,str(exc)+'。\n')
        except BlockingIOError:parser.exit(1,'另一采集任务正在运行。\n')
        except (meter.Exhausted,fin.BudgetReached):parser.exit(1,'吉客云调用额度不足，停止采集。\n')
        except (OSError,sqlite3.Error):parser.exit(1,'吉客云查询或本地存储失败。\n')
        except (ValueError,TypeError,KeyError,RecursionError,OverflowError,AttributeError):
            parser.exit(1,'主体、财务数据或分页校验失败。\n')
        print(json.dumps(result,ensure_ascii=False))
        if not result['published']:raise SystemExit(1)
        return
    if args.start or args.end:parser.error('日期仅适用于 finance-window')
    finance._private(ROOT)
    if args.used is not None:meter.budget(ROOT,action='sync',floor=args.used)
    if args.job!='status':
        with open(ROOT/'.local-sync.lock','a',opener=lambda p,f:os.open(p,f|os.O_NOFOLLOW,0o600)) as lock:
            fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
            try:
                with api.local_budget(meter,ROOT):print(refresh(ROOT,args.job))
            except meter.Exhausted as exc:print(exc)
    print(json.dumps(report(ROOT),ensure_ascii=False,indent=2))
if __name__=='__main__':main()
