"""Local, read-only 30-day collection by Beijing order time, independent of the production collector."""
from contextlib import contextmanager, closing
import datetime as dt
import fcntl
import hashlib
import json
import os
from pathlib import Path
import sqlite3
import sys
import tempfile
import time
from unittest.mock import patch

import jackyun_api as api
import jky_channels
import order_snapshot as snap
from jky_local_catalog import ROOT, store
from sales_amounts import _parse_cents

NAME = 'orders-month.sqlite3'
PAGE = 200
FIELDS = ','.join(dict.fromkeys((*snap.FIELDS, 'shopCode','auditTime','stockoutNo','consignTime',
    'logisticName','mainPostid','extraLogisticNo','pickUpTime','signingTime','companyName','payment')))
TIME = snap.TIME_FORMAT
SECOND = dt.timedelta(seconds=1)
MAX_CALLS = 650
MAX_LINES = 300000
MAX_ORDERS = 200000


def window(now):
    end = now.replace(microsecond=0) - dt.timedelta(minutes=2)
    return end.replace(hour=0,minute=0,second=0)-dt.timedelta(days=29),end


def month_window(start,end,observed):
    first,last,at = map(snap.date_time,(start,end,observed))
    if not first <= last <= at <= snap._now() or last-first >= dt.timedelta(days=30):
        raise ValueError('下单时间范围无效')
    return first,last


@contextmanager
def month_scope():
    # Only the local isolated reader can use a 30-day file. Network calls use one day each.
    with patch.multiple(snap, _window=month_window, MAX_LINES=MAX_LINES, MAX_ORDERS=MAX_ORDERS):
        yield


def stamp(v):
    try:
        d=snap.date_time(v)
        return v if d.year>=2000 and d<=snap._now() else ''
    except ValueError:
        return ''


def shipping(order):
    text=snap._label
    ids=[text(order.get('mainPostid'))]
    extra=order.get('extraLogisticNo')
    if isinstance(extra,str) and len(extra)<1500:
        ids.extend(text(v) for v in extra.split(','))
    return dict(order_no=snap._text(order.get('tradeNo')),carrier=text(order.get('logisticName')),
                tracking_no=' · '.join(dict.fromkeys(v for v in ids if v and v!='0')),
                stockout_no=text(order.get('stockoutNo')),shipped_at=stamp(order.get('consignTime')),
                picked_at=stamp(order.get('pickUpTime')),signed_at=stamp(order.get('signingTime')),
                audited_at=stamp(order.get('auditTime')),company=text(order.get('companyName')),
                due_cents=_parse_cents(order.get('payment')) if order.get('chargeCurrencyCode')=='CNY' else None)


def lines(order,ref,channels):
    details=order.get('goodsDetail')
    if not isinstance(details,list) or not details:
        raise ValueError('缺商品行')
    header=snap._single_number(order.get('onlineTradeNo'))
    fallback=header if header and all(isinstance(i,dict) and (i.get('sourceTradeNo') in (None,'')
                or snap._optional(i['sourceTradeNo'])==header) for i in details) else ''
    packs=snap._assemblies(order,ref)
    rows=[snap._line(order,item,ref,packs,fallback) for item in details]
    if channels:
        for row in rows:
            channels.apply(row,order)
    return rows


def read_day(fetch, start, end, channels=None, *, page_size=PAGE, archive=1):
    if snap.date_time(start).date()!=snap.date_time(end).date() or not start<=end or not 1<=page_size<=PAGE:
        raise ValueError('仅允许按日查询')
    rows,delivery,seen=[],[],set()
    excluded=0
    index,cursor,total=0,'',None
    while True:
        request=dict(startTradeTime=start,endTradeTime=end,fields=FIELDS,scrollId=cursor,
                     pageSize=page_size,pageIndex=index,hasTotal=1,isTableSwitch=archive)
        reply=fetch(request)
        r=reply.get('result')
        if str(reply.get('code'))!='200' or not isinstance(r,dict) or r.get('noPrivilegeItem') or r.get('desensitizationItem'):
            raise ValueError('销售单读取权限或响应异常')
        d=r['data']
        batch=d.get('trades')
        if batch is None and d.get('totalResults') in (0,'0'):
            batch=[]
        n=snap.whole(d['totalResults']) if 'totalResults' in d else None
        if (not isinstance(batch,list) or len(batch)>page_size or (index and n!=total)
            or (n is not None and len(batch)!=min(page_size,n-len(seen))) or len(seen)+len(batch)>MAX_ORDERS):
            raise ValueError('分页不完整')
        total=n
        if channels:
            for order in batch:
                if order.get('shopcode') and not order.get('shopCode'):
                    order['shopCode']=order['shopcode']
            channels.prepare(batch)
        for order in batch:
            ref=snap._text(order['tradeId'])
            if ref in seen or not start<=order['tradeTime']<=end:
                raise ValueError('重复或跨期')
            seen.add(ref)
            if str(order.get('isDelete')).lower() not in ('0','false','否'):
                excluded+=1
                continue
            try:
                group=lines(order,ref,channels)
                info=shipping(order)
            except (KeyError,TypeError,ValueError,ArithmeticError):
                excluded+=1
                continue
            rows.extend(group)
            delivery.append(info)
        if len(seen)==total or (total is None and len(batch)<page_size):
            break
        cursor=d.get('scrollId')
        if not isinstance(cursor,str) or not cursor.strip() or len(cursor)>4096:
            raise ValueError('缺少翻页游标')
        index+=1
    return dict(rows=rows, deliveries=delivery, excluded=excluded, start=start, end=end, count=len(seen))


def publish(path,start,end,parts):
    rows,deliveries,excluded=[],{},0
    for day in parts:
        if day['count']!=len(day['deliveries'])+day['excluded']:
            raise ValueError('订单数量不匹配')
        for info in day['deliveries']:
            if info['order_no'] in deliveries:
                raise ValueError('同一销售单重复出现')
            deliveries[info['order_no']]=info
        rows.extend(day['rows'])
        excluded+=day['excluded']
    if not rows or len(rows)>MAX_LINES or len(deliveries)>MAX_ORDERS:
        raise ValueError('空报表或超过本地容量')
    if {r['order_no'] for r in rows}!=set(deliveries) or any(not start<=r['ordered_at']<=end
            and not (r['ordered_at']=='' and snap.LOCAL_EXPORT_END==end and path.name=='orders-export.sqlite3') for r in rows):
        raise ValueError('部分订单范围不完整')
    with tempfile.TemporaryDirectory(dir=path.parent) as tmp, month_scope():
        work=Path(tmp)/NAME
        snap.publish(work,dict(start=start,end=end,observed_at=str(snap._now()),excluded_orders=excluded,rows=rows))
        with closing(sqlite3.connect(work)) as db, db:
            db.execute('CREATE INDEX by_number ON lines(order_no)')
            db.execute('CREATE TABLE delivery(order_no TEXT PRIMARY KEY, carrier TEXT, tracking_no TEXT, stockout_no TEXT, shipped_at TEXT, picked_at TEXT, signed_at TEXT, audited_at TEXT, company TEXT, due_cents INTEGER, source_audit TEXT, source_logistics TEXT, source_dispatch TEXT)')
            db.executemany('INSERT INTO delivery VALUES(:order_no,:carrier,:tracking_no,:stockout_no,:shipped_at,:picked_at,:signed_at,:audited_at,:company,:due_cents,:source_audit,:source_logistics,:source_dispatch)',
                           (dict({'source_audit':'','source_logistics':'','source_dispatch':''},**d) for d in deliveries.values()))
        if snap.page(work)['total']!=len(rows):
            raise ValueError('重新读取失败')
        os.replace(work,path)
    return dict(orders=len(deliveries),lines=len(rows),excluded=excluded,
                tracking=sum(bool(r['tracking_no']) for r in deliveries.values()))


def collect(app,folder=ROOT):
    first,last=window(snap._now())
    start,end=str(first),str(last)
    calls=0
    def read(params):
        nonlocal calls
        calls+=1
        if calls>MAX_CALLS:
            raise ValueError('本轮查询限额')
        # No externally supplied method, fields, dates or URLs.
        if (params['fields']!=FIELDS or params['isTableSwitch'] not in (1,2) or
                not start<=params['startTradeTime']<=params['endTradeTime']<=end):
            raise ValueError('超出查询范围')
        if calls>1:
            time.sleep(.25)
        return api._send_read(api.SALES,params,app,35,24_000_000)
    channels=jky_channels.Lookup(lambda p:api.call(jky_channels.METHOD,p,app),limit=5)
    cache=folder/'month-progress'
    cache.mkdir(mode=0o700,exist_ok=True)
    if cache.is_symlink() or cache.stat().st_mode & 0o077 or cache.stat().st_uid!=os.geteuid():
        raise ValueError('进度目录无效')
    # Only resume verified, complete days for the same credential and requested month.
    scope=hashlib.sha256((app['app_key']+FIELDS+start).encode()).hexdigest()
    parts,failed=[],[]
    # A tenant may not retain any archived orders. Finish active days before
    # requesting archives and never silently promote a failed day to zero.
    for mode in (1,2):
        for day in range(30):
            lo=first+dt.timedelta(days=day)
            hi=min(lo+dt.timedelta(days=1)-SECOND,last)
            target=cache/(str(lo.date())+'-'+str(mode)+'.json')
            part=None
            if target.exists() and not target.is_symlink() and not target.stat().st_mode&0o077 and 0<=time.time()-target.stat().st_mtime<3600:
                old=json.loads(target.read_text(encoding='utf8'))
                if old.get('scope')==scope and old.get('start')==str(lo) and old.get('end')==str(hi):
                    part=old
            if part is None:
                try:
                    part=read_day(read,str(lo),str(hi),channels,archive=mode)
                except (ValueError,TypeError,KeyError,ArithmeticError,OSError) as exc:
                    trace=exc.__traceback__
                    while trace.tb_next: trace=trace.tb_next
                    failed.append([target.stem,type(exc).__name__,Path(trace.tb_frame.f_code.co_filename).name,trace.tb_lineno])
                    if len(failed)>=3: break
                    continue
                store(cache,target.name,dict(part,scope=scope))
            parts.append(part)
            print(str(lo.date()), '日常' if mode==1 else '归档',part['count'],'单',flush=True)
        store(folder,'order-progress.json',dict(start=start,end=end,completed=len(parts),calls=calls,errors=failed))
        if failed:
            raise ValueError('请核对未取回的分段')
    result=publish(folder/NAME,start,end,parts)
    print('已保存最近 30 天',result['orders'],'单',result['lines'],'行，含运单号',result['tracking'],'单，另排除删除、无商品或无效信息',result['excluded'],'单。',flush=True)
    for path in cache.glob('????-??-??-[12].json'):
        path.unlink(missing_ok=True)
    return result


def run(app,folder=ROOT):
    if (not isinstance(app,dict) or set(app)!={'app_key','app_secret'} or not all(
            isinstance(v,str) and 5<=len(v)<=256 and v.isascii() and v.isprintable() and '*' not in v for v in app.values())
            or folder.is_symlink() or folder.parent.is_symlink() or folder.stat().st_mode&0o077
            or folder.stat().st_uid!=os.geteuid()):
        raise ValueError('连接信息不可用')
    with open(folder/'.month.lock','a',opener=lambda p,f:os.open(p,f|os.O_NOFOLLOW,0o600)) as lock:
        fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
        ok=True
        first,last=window(snap._now())
        try:
            collect(app,folder)
        except (OSError,ValueError,TypeError,KeyError,ArithmeticError,sqlite3.Error) as e:
            print('订单采集未完成，保留原快照和已核对的日进度。',type(e).__name__,flush=True)
            ok=False
        try:
            from qa.local_jky_finance import collect as finance
            report=finance(app,folder,str(first),str(last))
            print('财务核验', ' '.join(k+'='+str(v) for k,v in report.items()
                    if k in ('sales','payable','customer_balance','supplier_balance','calls','links','settlements','settlement_calls') and (type(v)==int or v in ('upstream','upstream_null','validation','pending','units_unsubscribed'))),flush=True)
            if not all(type(report.get(k))==int for k in ('sales','payable','customer_balance','settlements')):
                ok=False
        except (ImportError,OSError,ValueError,TypeError,KeyError,ArithmeticError,sqlite3.Error) as e:
            print('财务读取未完成。',type(e).__name__,flush=True)
            ok=False
        return ok
