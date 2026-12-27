"""Read a local, separately labeled Fangzhou material-library subtotal.

This snapshot is reference evidence, not an official ERP full-promotion
total and never an input to billing, account attribution or percentages.
"""
from datetime import date, datetime, timedelta, timezone
import json
import os
from pathlib import Path
import re
import stat

from qa import local_qc_reports

SOURCE_URL = 'https://agent.oceanengine.com/admin/agent_material_center/video'
BLOB = 'fangzhou-video-library-observation.json'
SCOPE = 'fangzhou_video_library'
DAILY = re.compile(r'fangzhou-material-([0-9]{4}-[0-9]{2}-[0-9]{2})\.json')
IDENTIFIER = re.compile(r'[0-9]{1,32}')
ROW_FIELDS = {'account_id','material_id','first','quality','cost_cents'}
SAFE_INT = 2**53-1
AMOUNTS = ('first_cents','quality_cents','overlap_cents')
COUNTS = ('first_rows','quality_rows','accounts')
SHANGHAI = timezone(timedelta(hours=8))
CAPTURE = re.compile(r'[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}(?:\.[0-9]{1,6})?\+08:00')
MAX_BYTES = 24*1024*1024


def capture_time(value,day):
    if not isinstance(value,str) or not CAPTURE.fullmatch(value):
        raise ValueError('采集时间须为带 +08:00 的北京时间')
    stamp=datetime.fromisoformat(value)
    if stamp.date().isoformat()<day or stamp>datetime.now(SHANGHAI)+timedelta(minutes=5):
        raise ValueError('采集时间早于报表日期或超出当前时间')
    return stamp


def _snapshot(file,limit):
    # Avoid combining bytes from the previous version and mtime from its
    # replacement when a reader and an intraday publisher overlap.
    for _ in range(2):
        before=file.lstat()
        raw=local_qc_reports._private(file,limit)
        after=file.lstat()
        if os.path.samestat(before,after) and before.st_mtime_ns==after.st_mtime_ns:
            return json.loads(raw,object_pairs_hook=local_qc_reports._unique),after.st_mtime_ns
    raise ValueError('快照正在更新')


def _time_fields(doc,mtime_ns):
    if 'captured_at' in doc:
        stamp=capture_time(doc['captured_at'],doc['day'])
        return dict(captured_at=stamp.isoformat(),capture_source='source')
    seconds,ns=divmod(mtime_ns,10**9)
    stamp=datetime.fromtimestamp(seconds,SHANGHAI).replace(microsecond=ns//1000)
    return dict(captured_at=stamp.isoformat(),capture_source='file_mtime')


def _daily(file,day):
    doc,mtime_ns=_snapshot(file,MAX_BYTES)
    if (not isinstance(doc,dict) or set(doc)-{'captured_at'}!={'day','source_url','scope','rows'}
            or doc['day']!=day or doc['source_url']!=SOURCE_URL or doc['scope']!=SCOPE
            or not isinstance(doc['rows'],list) or len(doc['rows'])>100000):
        raise ValueError('方舟素材日文件无效')
    seen,accounts=set(),set()
    totals=dict(first_rows=0,quality_rows=0,overlap_rows=0,first_cents=0,quality_cents=0,overlap_cents=0)
    for row in doc['rows']:
        if (not isinstance(row,dict) or set(row)-{'name'}!=ROW_FIELDS
                or ('name' in row and (not isinstance(row['name'],str) or not row['name'].strip()
                    or len(row['name'])>240 or not row['name'].isprintable()))
                or not isinstance(row['material_id'],str) or not IDENTIFIER.fullmatch(row['material_id'])
                or not isinstance(row['account_id'],str) or row['account_id'].count(',')>=100000
                or type(row['first']) is not bool or type(row['quality']) is not bool
                or not (row['first'] or row['quality']) or type(row['cost_cents']) is not int
                or not 0<=row['cost_cents']<=SAFE_INT):
            raise ValueError('方舟素材明细无效')
        # The source may report a single inseparable amount for several
        # advertisers. Expand membership only for duplicate checks and counts.
        members=row['account_id'].split(',')
        for account in members:
            if not IDENTIFIER.fullmatch(account):
                raise ValueError('方舟素材账户无效')
            key=(account,row['material_id'])
            if key in seen:
                raise ValueError('同账户素材重复')
            seen.add(key)
            accounts.add(account)
            if len(accounts)>100000 or len(seen)>1000000:
                raise ValueError('方舟素材账户明细过多')
        row['account_id']=','.join(sorted(members))
        for label,match in (('first',row['first']),('quality',row['quality']),
                            ('overlap',row['first'] and row['quality'])):
            if match:
                totals[label+'_rows']+=1
                totals[label+'_cents']+=row['cost_cents']
    if totals['first_cents']+totals['quality_cents']-totals['overlap_cents']>SAFE_INT:
        raise ValueError('方舟素材小计过大')
    return dict(doc,state='ready',accounts=len(accounts),**totals,**_time_fields(doc,mtime_ns))


def _legacy(root):
    file=root/BLOB
    if not file.exists() and not file.is_symlink():
        return dict(state='missing')
    try:
        body,mtime_ns=_snapshot(file,16*1024)
        required={'day','source_url','scope',*AMOUNTS,*COUNTS}
        if (not isinstance(body,dict) or set(body)-{'captured_at'}!=required or body['source_url']!=SOURCE_URL
                or body['scope']!=SCOPE or date.fromisoformat(body['day']).isoformat()!=body['day']
                or any(type(body[k]) is not int or not 0<=body[k]<=SAFE_INT for k in AMOUNTS)
                or any(type(body[k]) is not int or not 0<=body[k]<=100000 for k in COUNTS)
                or body['overlap_cents']>min(body['first_cents'],body['quality_cents'])
                or body['accounts']>body['first_rows']+body['quality_rows']
                or any(body[k] and not body[c] for k,c in zip(AMOUNTS[:2],COUNTS[:2]))):
            raise ValueError('方舟素材快照结构无效')
        return dict(body,state='ready',**_time_fields(body,mtime_ns))
    except (ValueError,OSError,TypeError,RecursionError):
        return dict(state='invalid')


def _dates(root):
    # Index filenames only. Opening every historical report on each click
    # would make single-day queries scale with the volume of the archive.
    days=set()
    for file in root.iterdir():
        match=DAILY.fullmatch(file.name)
        if not match:
            continue
        try:
            day=date.fromisoformat(match[1]).isoformat()
            info=file.lstat()
        except (ValueError,OSError):
            continue
        if (stat.S_ISREG(info.st_mode) and info.st_uid==os.geteuid() and info.st_nlink==1
                and not info.st_mode & 0o077):
            days.add(day)
    return days


def report(root,args):
    if set(args)!= {'day'} or not isinstance(args['day'],str):
        raise ValueError('请选择单日素材报表')
    day=args['day']
    if date.fromisoformat(day).isoformat()!=day:
        raise ValueError('素材报表日期无效')
    source=os.getenv('ERP_JKY_ORDERS_FILE')
    if (os.getenv('ERP_LOCAL_CONTEXT')!='acceptance' or os.getenv('ERP_FULL_SUITE')=='1'
            or not source or Path(source).parent!=root):
        return dict(state='missing',day=day,available_days=[])
    days=set()
    try:
        info=root.lstat()
        if (not stat.S_ISDIR(info.st_mode) or info.st_uid!=os.geteuid() or info.st_mode & 0o077):
            raise ValueError('方舟素材目录无效')
        days=_dates(root)
        old=_legacy(root)
        if old['state']=='ready':
            days.add(old['day'])
        file=root/('fangzhou-material-'+day+'.json')
        if file.exists() or file.is_symlink():
            # Never fall back to the older summary if the exact day's detail
            # is corrupt or fails the private-file checks.
            from qa import fangzhou_days
            return fangzhou_days.with_reference(root,dict(_daily(file,day),available_days=sorted(days,reverse=True)))
        if old.get('day')==day:
            return dict(old,available_days=sorted(days,reverse=True))
        state='invalid' if old['state']=='invalid' else 'missing'
    except (ValueError,OSError,TypeError,RecursionError):
        state='invalid'
        days.discard(day)
    return dict(state=state,day=day,available_days=sorted(days,reverse=True))
