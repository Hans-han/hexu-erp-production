"""Validate the two independently filtered Fangzhou library lists for one day.

Run offline with a JSON export containing day, first, quality. Each selector
has count and rows. Only the fixed local acceptance directory may be used.
An explicit --refresh may replace a valid older snapshot, after archiving it.
"""
import argparse
import fcntl
import json
import os
from datetime import date
from pathlib import Path
import tempfile

from qa import local_video_materials as video, local_qc_reports as qc


def merge(data):
    if (not isinstance(data,dict) or set(data)-{'captured_at'}!={'day','first','quality'}
            or not isinstance(data['day'],str) or date.fromisoformat(data['day']).isoformat()!=data['day']):
        raise ValueError('请选择同一天的两份报表')
    entries={}
    for key in ('first','quality'):
        part=data[key]
        if (not isinstance(part,dict) or set(part)!={'day','count','rows'} or part['day']!=data['day']
                or type(part['count']) is not int or not isinstance(part['rows'],list)
                or part['count']!=len(part['rows']) or not 0<=part['count']<=100000):
            raise ValueError('日期不同或未取完全部分页')
        for row in part['rows']:
            if (not isinstance(row,dict) or set(row)-{'name'}!=video.ROW_FIELDS
                    or not isinstance(row['account_id'],str) or not isinstance(row['material_id'],str)
                    or type(row['cost_cents']) is not int or type(row['first']) is not bool
                    or type(row['quality']) is not bool or row[key] is not True):
                raise ValueError('筛选条件与素材标签不符')
            ids=','.join(sorted(row['account_id'].split(',')))
            ref=ids,row['material_id']
            record=dict(row,account_id=ids)
            prev,labels=entries.setdefault(ref,(record,set()))
            if prev!=record or key in labels:
                raise ValueError('素材重复或两表金额、标签不符')
            labels.add(key)
    for row,labels in entries.values():
        if any(row[k] is not (k in labels) for k in ('first','quality')):
            raise ValueError('两份报表的双标签交集不一致')
    doc=dict(day=data['day'],source_url=video.SOURCE_URL,scope=video.SCOPE,
             rows=[r for r,_ in entries.values()])
    if 'captured_at' in data:
        doc['captured_at']=video.capture_time(data['captured_at'],doc['day']).isoformat()
    return doc


def _replace(target,tmp,prior,directory):
    """Archive exact private bytes before the atomic swap. Never hard-link a reader's source."""
    day=prior['day']
    old=target.lstat()
    raw=qc._private(target,video.MAX_BYTES)
    with tempfile.NamedTemporaryFile(dir=target.parent,prefix='fangzhou-history-'+day+'-',
                                     suffix='.json',delete=False) as backup:
        archive=Path(backup.name)
        try:
            backup.write(raw)
            backup.flush()
            os.utime(archive,ns=(old.st_atime_ns,old.st_mtime_ns))
            os.fsync(backup.fileno())
            os.fsync(directory)
            if video._daily(archive,day)!=prior:
                raise ValueError('素材存档与旧版不一致')
            current=target.lstat()
            if not os.path.samestat(old,current) or current.st_ctime_ns!=old.st_ctime_ns:
                raise ValueError('当前快照已变化，请重新核对')
        except (OSError,ValueError):
            archive.unlink(missing_ok=True)
            raise
    os.replace(tmp,target)
    os.fsync(directory)


def _commit(target,tmp,result,refresh,timed,directory):
    # Serialize comparison, archive and replacement across concurrent importers.
    fcntl.flock(directory,fcntl.LOCK_EX)
    try:
        os.link(tmp,target)
    except FileExistsError:
        prior=video._daily(target,result['day'])
        same=prior['rows']==result['rows']
        if not refresh:
            if same:
                return
            raise ValueError('当日已有其他快照，需先核查差异')
        if not timed:
            raise ValueError('刷新须提供采集时间或原始导出文件')
        captured=video.capture_time(result['captured_at'],result['day'])
        previous=video.capture_time(prior['captured_at'],prior['day'])
        if captured==previous and same:
            return
        if captured<=previous:
            raise ValueError('采集时间须晚于当日已有快照')
        if any((prior[key+'_rows'] and not result[key+'_rows']) or
               result[key+'_cents']<prior[key+'_cents'] for key in ('first','quality')):
            raise ValueError('标签明细缺失或累计消耗回退，请先核对原报表')
        _replace(target,tmp,prior,directory)
    else:
        tmp.unlink()
        os.fsync(directory)


def publish(folder,data,*,refresh=False,captured_at=None,export_mtime_ns=None):
    source=os.environ.get('ERP_JKY_ORDERS_FILE')
    if (type(refresh) is not bool or (source and Path(source).parent.resolve()!=folder)
            or os.environ.get('ERP_LOCAL_CONTEXT')!='acceptance' or os.getenv('ERP_FULL_SUITE')=='1'
            or folder!=folder.resolve() or (folder/'orders-partial.sqlite3').is_symlink()
            or not (folder/'orders-partial.sqlite3').is_file()
            or (folder/'orders-partial-acceptance').is_symlink()
            or (folder/'orders-partial-acceptance/local.sqlite3').is_symlink()
            or not (folder/'orders-partial-acceptance/local.sqlite3').is_file()):
        raise ValueError('仅限本机验收账套')
    doc=merge(data)
    if captured_at is not None:
        stamp=video.capture_time(captured_at,doc['day']).isoformat()
        if 'captured_at' in doc and doc['captured_at']!=stamp:
            raise ValueError('采集时间不一致')
        doc['captured_at']=stamp
    timed='captured_at' in doc or export_mtime_ns is not None
    raw=qc._private(folder/'ads.json',32*1024*1024)
    feed=json.loads(raw,object_pairs_hook=qc._unique)
    if not isinstance(feed,dict) or feed.get('source')!='qianchuan_agent':
        raise ValueError('请先核查广告账套')
    # Reuse the dashboard's full feed validation. A malformed row, duplicate
    # account or ambiguous mismatch marker must not authorize a publication.
    feed=qc._feed(raw,'0001-01-01','9999-12-31')
    known={r['advertiser_id'] for records in feed['days'].values() for r in records if not r['mismatch']}
    target=folder/('fangzhou-material-'+doc['day']+'.json')
    handle=tempfile.NamedTemporaryFile(dir=folder,mode='w',encoding='utf-8',delete=False)
    tmp=Path(handle.name)
    try:
        with handle:
            json.dump(doc,handle,ensure_ascii=False,allow_nan=False,separators=(',',':'))
            handle.flush()
            if 'captured_at' not in doc and export_mtime_ns is not None:
                os.utime(tmp,ns=(export_mtime_ns,export_mtime_ns))
            os.fsync(handle.fileno())
        result=video._daily(tmp,doc['day'])
        if timed:
            video.capture_time(result['captured_at'],doc['day'])
        members={a for r in result['rows'] for a in r['account_id'].split(',')}
        if not members<=known:
            raise ValueError('有素材未能关联本账套账户，请确认登录的代理商范围')
        directory=os.open(folder,os.O_DIRECTORY|os.O_NOFOLLOW)
        try:
            _commit(target,tmp,result,refresh,timed,directory)
        finally:
            os.close(directory)
    finally:
        tmp.unlink(missing_ok=True)
    return {k:result[k] for k in ('day','accounts','first_rows','quality_rows',
                                   'first_cents','quality_cents','overlap_rows','overlap_cents')}


if __name__=='__main__':
    cli=argparse.ArgumentParser(description=__doc__)
    cli.add_argument('folder',type=Path)
    cli.add_argument('export',type=Path)
    cli.add_argument('--refresh',action='store_true',help='校验时间、备份旧快照后刷新当日数据')
    cli.add_argument('--captured-at',help='采集时间，如 2026-12-27T10:30:00+08:00')
    args=cli.parse_args()
    data,mtime_ns=video._snapshot(args.export,32*1024*1024)
    print(publish(args.folder.absolute(),data,refresh=args.refresh,captured_at=args.captured_at,
                  export_mtime_ns=mtime_ns))
