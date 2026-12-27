"""Collect up to seven days of Jackyun orders to a new private, local snapshot.

    python3 -B -m qa.jky_recent SOURCE_DIR NEW_DIR

SOURCE_DIR contains orders-partial.sqlite3. NEW_DIR must not already exist.
Only the rolling order feed (including CRM and delivery) is staged here. No
signatures, web evidence, staff logins, user decisions or cloud jobs are copied.
"""
import argparse
from contextlib import closing
from datetime import datetime, timedelta, time
import json
import os
from pathlib import Path
import sqlite3
import subprocess
import tempfile
from time import sleep

import full_runtime
import jackyun_api as api
import order_snapshot as snap
from qa import jky_month, local_sync, sales_period, local_wms
from qa.stage_history_day import NAME, _append, _copy, require

DAYS = 184
MAX_REQUESTS = 52
SECOND = timedelta(seconds=1)


def collect_day(fetch, day, through):
    start = datetime.combine(day, time())
    end = min(through, start+timedelta(days=1)-SECOND)
    require(start <= end <= snap._now(), '下单日期无效')
    parties = {}
    def page(params):
        data = fetch(params)
        require(type(data) is dict and type(data.get('result')) is dict, '未返回销售单')
        result = data['result']
        wrapper = result['data']
        require(type(wrapper) is dict and all(not obj.get('noPrivilegeItem') and not obj.get('desensitizationItem')
                                              for obj in (data,result,wrapper)), '销售单字段受限')
        trades = wrapper.get('trades') or []
        require(type(trades) is list and all(type(row) is dict for row in trades),'销售单结构异常')
        more = any(str(obj.get('hasNext')).lower() in ('1','true') for obj in (wrapper,result))
        if more:
            require(len(trades)==params['pageSize'], '短页仍有后续数据')
            if wrapper.get('totalResults') is not None:
                require(len(parties)+len(trades)<snap.whole(wrapper['totalResults']), '分页总数矛盾')
        for order in trades:
            number = snap._text(order['tradeNo'])
            require(number not in parties, '单号重复')
            parties[number] = (snap._optional(order.get('customerCode')),snap._optional(order.get('shopId')))
        return data

    part = jky_month.read_day(page,str(start),str(end))
    require(part['count'] and not part['excluded'], '当日为空或包含无法验证的订单，保留原快照')
    for row in part['rows']:
        row['customer_code'],row['channel_id'] = parties[row['order_no']]
    for delivery in part['deliveries']:
        delivery.update(source_audit='',source_logistics='',source_dispatch='')
    return dict(part,mode=1,observed=str(snap._now()))


def _retain(path, first, last):
    """Prune the copy only. Always re-read the open day from 00:00."""
    with closing(sqlite3.connect(path)) as db,db:
        db.execute('PRAGMA trusted_schema=OFF')
        db.execute('BEGIN IMMEDIATE')
        (start,end,observed,excluded), = db.execute('SELECT start,end,observed_at,excluded FROM snapshot LIMIT 2')
        lo, hi = sales_period.valid(start,end,observed)
        manifest = snap.history_coverage(db,lo,hi)
        require(manifest['days']==manifest['expected'] and not excluded, '原快照覆盖不完整，不能自动滚动')
        require(lo<=first<=last<=hi and last.time()==time(23,59,59), '保留区间异常')
        require(not db.execute("SELECT 1 FROM lines WHERE ordered_at IS NULL OR ordered_at='' LIMIT 1").fetchone(),
                '存在下单日期不明的行，不能自动裁剪')
        reopen = {(row[0],row[1]) for row in db.execute(
            'SELECT order_no,line_id FROM lines WHERE ordered_at>?',(str(last),))}
        db.execute('CREATE TEMP TABLE omitted AS SELECT order_no,line_id FROM lines WHERE ordered_at NOT BETWEEN ? AND ?',
                   (str(first),str(last)))
        db.execute('DELETE FROM crm WHERE line_id IN (SELECT line_id FROM omitted)')
        db.execute('DELETE FROM delivery WHERE order_no IN (SELECT order_no FROM omitted)')
        db.execute('DELETE FROM lines WHERE line_id IN (SELECT line_id FROM omitted)')
        db.execute('DELETE FROM import_issues WHERE ordered_at NOT BETWEEN ? AND ?',(str(first),str(last)))
        db.execute('DELETE FROM imported_days WHERE day NOT BETWEEN ? AND ?',(str(first.date()),str(last.date())))
        db.execute('UPDATE snapshot SET start=?,end=?,size=(SELECT count(*) FROM lines)',(str(first),str(last)))
        days=(last.date()-first.date()).days+1
        db.execute('UPDATE coverage SET since=?,days=?,expected=?,archive=0',(str(first.date()),days,days))
        snap.history_coverage(db,first,last)
        return reopen


def stage(base, destination, through, fetch):
    src = Path(base).absolute()/NAME
    target = Path(destination).absolute()
    require(not full_runtime.enabled() and os.getenv('ERP_LOCAL_CONTEXT')=='acceptance','只允许本地隔离采集')
    require(not os.path.lexists(target) and target.parent.is_dir() and target.resolve()==target,
            '请使用新的本机目录')
    require(not target.is_relative_to(src.parent.resolve()), '请将增量暂存到原目录之外')
    require(not any(os.path.lexists(str(src)+suffix) for suffix in ('-wal','-shm','-journal')), '原快照存在未处理日志')
    require(through<=snap._now() and not through.microsecond, '采集时点无效')
    with tempfile.TemporaryDirectory(prefix='.recent-',dir=target.parent) as tmp:
        folder=Path(tmp)/'snapshot'
        folder.mkdir(mode=0o700)
        work=folder/NAME
        stamp=_copy(src,work)
        with closing(sqlite3.connect(work)) as db:
            db.execute('PRAGMA trusted_schema=OFF')
            (start,end,observed),=db.execute('SELECT start,end,observed_at FROM snapshot LIMIT 2')
        lo,hi=sales_period.valid(start,end,observed)
        require(hi<through, '当前时点没有更新的数据')
        first=(hi+SECOND).date()
        last=through.date()
        require(0<=(last-first).days<7, '仅自动补最近七个下单日')
        floor=max(lo,datetime.combine(last-timedelta(days=DAYS-1),time()))
        reopen=_retain(work,floor,datetime.combine(first,time())-SECOND)
        counts=[]
        for i in range((last-first).days+1):
            day=first+timedelta(days=i)
            part=collect_day(fetch,day,through)
            if day==first and reopen:
                require(reopen.issubset((row['order_no'],row['line_id']) for row in part['rows']),
                        '本次日内查询遗漏已有订单，需复核')
            stats=_append(work,day,part,from_api=True)
            counts.append(dict(day=str(day),orders=part['count'],lines=len(part['rows']),
                               dual_ids=stats['dual_ids'],customer_codes=stats['customer_codes']))
        require(not any(os.path.lexists(str(src)+suffix) for suffix in ('-wal','-shm','-journal')),
                '采集期间原快照出现未处理日志')
        require(not os.path.lexists(target) and local_wms._private_file(src)==stamp, '采集过程中快照发生变化')
        folder.rename(target)
    return dict(start=str(floor),through=str(through),read=counts,orders=stats['total_orders'],lines=stats['total_lines'])


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('source',type=Path)
    parser.add_argument('destination',type=Path)
    args=parser.parse_args()
    if full_runtime.enabled() or os.getenv('ERP_FULL_SUITE')=='1':
        parser.error('仅供本机验收')
    os.environ['ERP_LOCAL_CONTEXT']='acceptance'
    os.umask(0o077)
    remaining=MAX_REQUESTS
    app=None
    def fetch(params):
        nonlocal app,remaining
        if remaining<=0:
            raise local_sync.meter.Exhausted()
        if app is None:
            if not local_sync.meter.budget(local_sync.ROOT)['available']:
                raise local_sync.meter.Exhausted()
            with closing(api.gateway(8)) as gw:
                gw.connect()
            app=local_sync._keychain()
        else:
            sleep(.35)
        remaining-=1
        return api._send_read(api.SALES,params,app,28,24_000_000)
    try:
        with api.local_budget(local_sync.meter,local_sync.ROOT):
            stats=stage(args.source,args.destination,snap._now()-timedelta(minutes=2),fetch)
    except local_sync.meter.Exhausted:
        parser.exit(1,'预算或额度不足，保留原快照。\n')
    except subprocess.SubprocessError:
        parser.exit(1,'本机钥匙串未授权。\n')
    except (OSError,sqlite3.Error,LookupError,TypeError,ValueError,ArithmeticError):
        parser.exit(1,'未通过原单、网络或分页校验，保留原快照。\n')
    print(json.dumps(dict(stats,requests=MAX_REQUESTS-remaining),ensure_ascii=False))


if __name__=='__main__':
    main()
