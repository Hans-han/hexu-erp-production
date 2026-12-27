"""Import closed days from a full, unfiltered merged Jackyun export (local only)."""
import argparse
from collections import defaultdict
import datetime as dt
import fcntl
import hashlib
import json
import os
from pathlib import Path
from zipfile import ZipFile
from qa import month_export as excel, sales_period as period
from jky_local_catalog import store
import order_snapshot as snap

def read_closed(path,first,last,expected,root):
    """Read a complete export with a separately observed order count. Do not publish it."""
    if path.is_symlink() or not path.is_file() or path.stat().st_size>100_000_000:
        raise ValueError('文件异常')
    stamp=dt.datetime.fromtimestamp(path.stat().st_mtime,tz=snap.BJ).replace(tzinfo=None,microsecond=0)
    if not first<=last<=stamp.date()<=snap._now().date() or (last-first).days>=31:
        raise ValueError('请按下单时间分段导出，每段不超过31天')
    with ZipFile(path) as z:
        if sum(i.file_size for i in z.infolist())>500_000_000 or len([n for n in z.namelist() if n.startswith('xl/worksheets/sheet') and n.endswith('.xml')])!=1:
            raise ValueError('请选择单表销售单导出')
    digest=hashlib.sha256(path.read_bytes()).hexdigest()
    start,end=str(first)+' 00:00:00',str(last)+' 23:59:59'
    quarantine=[]
    part=excel.parse(path,start,end,root,strict=True,quarantine=quarantine)
    excluded={r['order_no'] for r in quarantine}
    if not expected or expected!=part['count']+len(excluded) or digest!=hashlib.sha256(path.read_bytes()).hexdigest():
        raise ValueError('与网页查询总单数不符或文件已改变')
    return part,stamp,digest,quarantine


def ingest(path,first,last,expected,root):
    part,stamp,digest,quarantine=read_closed(path,first,last,expected,root)
    excluded={r['order_no'] for r in quarantine}
    groups=defaultdict(list)
    delivery={r['order_no']:r for r in part['deliveries']}
    for r in part['rows']:
        snap._checked_row(r)
        groups[r['ordered_at'][:10]].append(r)
    cache=root/'sales-history'
    cache.mkdir(mode=0o700,exist_ok=True)
    if cache.is_symlink() or cache.stat().st_mode&0o077:raise PermissionError
    pending={}
    for day,rows in groups.items():
        # A partial final day and dates with no rows cannot certify coverage.
        if day>=str(stamp.date()) or (cache/(day+'-1.json')).exists():continue
        target=cache/(day+'-web.json')
        if target.is_symlink():raise PermissionError
        if target.exists():
            if json.loads(target.read_text())['digest']!=digest:
                raise ValueError('已存在其他导出版本，请核对 '+day)
            continue
        numbers=sorted({r['order_no'] for r in rows})
        pending[target.name]=dict(rows=rows,count=len(numbers),mode=1,digest=digest,
            start=day+' 00:00:00',end=day+' 23:59:59',observed=str(stamp),
            issues=[r for r in quarantine if r['ordered_at'][:10]==day],
            deliveries=[delivery[n] for n in numbers])
    for name,data in pending.items():
        store(cache,name,data)
    return dict(days=len(pending),excluded=len(excluded),orders=sum(x['count'] for x in pending.values()),
                lines=sum(len(x['rows']) for x in pending.values()))

def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('file',type=Path)
    parser.add_argument('start',type=dt.date.fromisoformat)
    parser.add_argument('end',type=dt.date.fromisoformat)
    parser.add_argument('orders',type=int)
    a=parser.parse_args()
    with open(period.CACHE/'.sync.lock','a',opener=lambda p,f:os.open(p,f|os.O_NOFOLLOW,0o600)) as lock:
        fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
        print(ingest(a.file,a.start,a.end,a.orders,period.ROOT),flush=True)
        period.publish(True)
if __name__=='__main__':main()
