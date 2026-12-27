"""Optional Beijing intraday preview. Independent from daily ledgers and delivery."""
import argparse
from datetime import datetime, timedelta
import fcntl
import json
import os
from pathlib import Path
import stat
import tempfile
import time

import advertiser_sync
import agent_feed
import agent_read
import jobs
from wallet_sync import numeric_id


MAX_ACCOUNTS = 200
MAX_BYTES = 128 * 1024
FULL_BATCH = 100
MAX_MINUTES = 90


def _check(ok):
    if not ok:
        raise ValueError('千川临时快照配置、时间、范围或数据未通过核验')


def _now(current):
    _check(isinstance(current,datetime) and current.utcoffset() is not None)
    return current.astimezone(jobs.CST).replace(microsecond=0)


def _path():
    path = Path(os.getenv('ERP_QC_INTRADAY_FILE',''))
    _check(path.is_absolute() and path.parts[-2:] == ('intraday','intraday.json')
           and path == path.resolve() and not path.is_symlink())
    for key in ('ERP_AGENT_FILE','ERP_QC_MATERIAL_FILE','ERP_MATERIAL_FILE',
                'ERP_QC_TOTAL_MATERIAL_FILE','ERP_QC_STANDARD_MATERIAL_FILE','ERP_DB'):
        if os.getenv(key):
            _check(Path(os.environ[key]).resolve() != path)
    return path


def _json(path):
    def unique(pairs):
        result = dict(pairs)
        _check(len(result)==len(pairs))
        return result
    with os.fdopen(os.open(path,os.O_RDONLY|os.O_NOFOLLOW|os.O_NONBLOCK),'rb') as f:
        meta = os.fstat(f.fileno())
        _check(stat.S_ISREG(meta.st_mode) and meta.st_nlink==1 and not meta.st_mode & 0o027
               and 0 < meta.st_size <= MAX_BYTES)
        data = f.read(MAX_BYTES+1)
        _check(len(data)==meta.st_size)
    doc = json.loads(data,object_pairs_hook=unique)
    _check(isinstance(doc,dict))
    return doc


def _scope(cfg, feed, now):
    _check(isinstance(cfg,dict) and set(cfg)=={'agent_id','account_ids','unit','max_requests'})
    agent, ids = cfg['agent_id'],cfg['account_ids']
    _check(agent==str(numeric_id(agent))==str(numeric_id(feed['agent_id']))
           ==os.getenv('ERP_REBATE_AGENT_ID') and cfg['unit'] in ('yuan','fen'))
    _check(isinstance(ids,list) and 1<=len(ids)<=MAX_ACCOUNTS
           and all(i==str(numeric_id(i)) for i in ids) and len(set(ids))==len(ids))
    requests = len(ids)+(len(ids)+FULL_BATCH-1)//FULL_BATCH
    _check(type(cfg['max_requests']) is int and requests<=cfg['max_requests']<=202)
    # Before the morning publication, the most recent closed roster may be
    # two days old. Check today's actual company again on the full report.
    basis = next((key for n in (1,2) if (key := (now.date()-timedelta(days=n)).isoformat())
                  in feed['days']),None)
    _check(basis is not None)
    owners = {}
    requested = set(ids)
    for row in feed['days'][basis]:
        aid = row['advertiser_id']
        if aid in requested:
            _check(aid not in owners and row['mismatch'] is False)
            owners[aid] = str(numeric_id(row['company_id']))
    _check(owners.keys()==requested)
    return owners, dict(day=now.date().isoformat(),temporary=True,requested=len(ids),
                        baseline_day=basis,requests=requests)


def plan(cfg, feed, now=None):
    """Read-only coverage and call budget. No token, name or account in the result."""
    return _scope(cfg,feed,_now(now if now is not None else jobs.now()))[1]


def _dates(record, day):
    for key in ('date','stat_date','stat_time','start_date','end_date'):
        if key in record:
            _check(record[key] in (day,day+(' 23:59:59' if key=='end_date' else ' 00:00:00')))


def collect(cfg, feed, token, *, fetcher=None, clock=jobs.now):
    """Explicit account-day reads only. Returns a preview, never database rows."""
    start = _now(clock())
    owners, info = _scope(cfg,feed,start)
    _check(isinstance(token,str) and 0<len(token)<=5000 and all(33<=ord(c)<=126 for c in token))
    day, agent, ids = info['day'], cfg['agent_id'], cfg['account_ids']
    calls = 0

    def request(endpoint, secret, params):
        nonlocal calls
        _check(calls<cfg['max_requests'])
        if calls and fetcher is None:
            time.sleep(1.2)
        _check(_now(clock()).date()==start.date())
        calls += 1
        reply = (fetcher or advertiser_sync.fetch)(endpoint,secret,params)
        _check(isinstance(reply,dict) and type(reply.get('code')) is int and reply['code']==0)
        data = reply['data']
        _check(isinstance(data,dict))
        page = data.get('page_info',{})
        _check(isinstance(page,dict) and page.get('has_more',False) in (False,0)
               and data.get('has_more',False) in (False,0))
        _dates(data, day)
        if endpoint=='qianchuan_spend':
            aid = str(params['advertiser_id'])
            _check(all(type(page.get(k,1)) is int and page.get(k,1)==1
                       for k in ('page','total_page','total_number')))
            rows = data.get('list',[data])
            _check(isinstance(rows,list) and len(rows)==1 and isinstance(rows[0],dict)
                   and not ('stat_cost' in data and 'list' in data))
            for record in (data,rows[0]):
                _dates(record,day)
                _check(str(record.get('advertiser_id',aid))==aid and
                       str(record.get('company_id',owners[aid]))==owners[aid] and
                       str(record.get('agent_id',agent))==agent)
            return dict(code=0,data=dict(list=rows))
        return reply

    accounts = {}
    for offset in range(0,len(ids),FULL_BATCH):
        batch = ids[offset:offset+FULL_BATCH]
        body = request('intraday_full',token,dict(agent_id=int(agent),start_date=day,end_date=day,
                       filtering=dict(advertiser_ids=list(map(int,batch))),cursor=0,cursor_size=len(batch)))['data']
        rows, page = body['data'], body['page_info']
        _check(isinstance(rows,list) and len(rows)==len(batch) and page.get('has_more') in (False,0)
               and page.get('count',len(batch))==len(batch) and page.get('total_page',1)==1)
        for row in rows:
            aid = str(numeric_id(row['advertiser_id']))
            _dates(row,day)
            _check(aid in batch and aid not in accounts and str(row['agent_id'])==agent
                   and str(row['company_id'])==owners[aid])
            accounts[aid] = dict(company_id=owners[aid],
                                 full_cents=agent_feed._require_safe_cents(row['roi2_cost'],'全域消耗'))
    standard = dict(accounts=[dict(id=i,product='千川临时监测',balance_endpoint='qianchuan') for i in ids],
                    qianchuan_spend=dict(unit=cfg['unit'],fields=['stat_cost'],records='list',
                        filtering=dict(marketing_goal='ALL',order_platform='QIANCHUAN',marketing_scene='ALL')))
    for aid, _, item in advertiser_sync.collect(standard,'intraday',token,day,request,clock):
        _check(item['temporary'] is True and 'standard_cents' not in accounts[aid])
        accounts[aid]['standard_cents'] = item['standard_cents']
    finish = _now(clock())
    _check(calls==info['requests'] and accounts.keys()==owners.keys())
    doc = dict(info,agent_id=agent,accounts=accounts,started_at=start.isoformat(),
               observed_at=finish.isoformat(),verified=len(accounts))
    _verify(doc,finish)
    return doc


def _verify(doc, now):
    _check(doc['temporary'] is True and doc['agent_id']==str(numeric_id(os.getenv('ERP_REBATE_AGENT_ID'))))
    start, end = (datetime.fromisoformat(doc[k]) for k in ('started_at','observed_at'))
    _check(start.tzinfo==end.tzinfo==jobs.CST and start<=end<=now and end-start<=timedelta(minutes=15)
           and start.date()==end.date() and end.date().isoformat()==doc['day'])
    rows = doc['accounts']
    _check(isinstance(rows,dict) and type(doc['requested']) is int and type(doc['verified']) is int
           and 1<=len(rows)<=MAX_ACCOUNTS and doc['requested']==doc['verified']==len(rows))
    total = 0
    for aid, row in rows.items():
        _check(str(numeric_id(aid))==aid and str(numeric_id(row['company_id']))==row['company_id'])
        for key in ('full_cents','standard_cents'):
            total += agent_feed._require_safe_cents(row[key],key)
    agent_feed._require_safe_cents(total,'临时消耗')
    return end


def status(now=None):
    """Server-side status for a permitted operator. Never return spend or identifiers."""
    now = _now(now if now is not None else jobs.now())
    state = dict(temporary=True,day=now.date().isoformat(),observed_at=None,
                 age_minutes=None,requested=None,verified=None)
    if not os.getenv('ERP_QC_INTRADAY_FILE') or not os.getenv('ERP_REBATE_AGENT_ID'):
        return dict(state,state='unconfigured')
    try:
        doc = _json(_path())
        stamp = _verify(doc,now)
        minutes = int((now-stamp).total_seconds()//60)
        state.update(observed_at=stamp.isoformat(),age_minutes=minutes)
        if stamp.date()!=now.date() or minutes>=MAX_MINUTES:
            return dict(state,state='stale')
        return dict(state,state='current',requested=doc['requested'],verified=doc['verified'])
    except FileNotFoundError:
        return dict(state,state='missing')
    except (ValueError,TypeError,OSError,LookupError,RecursionError,OverflowError,RuntimeError):
        return dict(state,state='unavailable')


def refresh(cfg,feed,token,*,fetcher=None,clock=jobs.now):
    """One isolated file and lock. A repeated hourly tick needs no new requests."""
    path = _path()
    with os.fdopen(os.open(str(path)+'.lock',os.O_RDWR|os.O_CREAT|os.O_NOFOLLOW,0o600),'wb') as lock:
        fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
        now = _now(clock())
        owners, _ = _scope(cfg,feed,now)
        if path.exists():
            previous = _json(path)
            stamp = _verify(previous,now)
            if stamp.replace(minute=0,second=0)==now.replace(minute=0,second=0) and owners=={
                    aid:r['company_id'] for aid,r in previous['accounts'].items()}:
                return status(now)
        doc = collect(cfg,feed,token,fetcher=fetcher,clock=clock)
        _check(_now(clock()).date()==now.date())
        with tempfile.NamedTemporaryFile(dir=path.parent,delete=False) as out:
            tmp = Path(out.name)
            try:
                out.write(json.dumps(doc,allow_nan=False,separators=(',',':')).encode())
                out.flush()
                os.fchmod(out.fileno(),0o640)
                os.fsync(out.fileno())
                os.replace(tmp,path)
            finally:
                tmp.unlink(missing_ok=True)
        return status(_now(clock()))


def main(argv=None):
    parser = argparse.ArgumentParser(description='千川当日临时消耗，独立于日结和推送')
    parser.add_argument('--config',type=Path,required=True)
    parser.add_argument('--collect',action='store_true',help='需同时启用临时采集开关')
    args = parser.parse_args(argv)
    try:
        cfg, feed = _json(args.config), agent_read.load()
        if not args.collect:
            result = plan(cfg,feed)
        else:
            _check(os.getenv('ERP_QC_INTRADAY_ENABLED')=='1' and args.config.resolve()!=_path())
            result = refresh(cfg,feed,os.environ['ERP_QC_INTRADAY_TOKEN'])
        print(json.dumps(result))
        return 0
    except (OSError,ValueError,TypeError,LookupError,RecursionError,OverflowError,RuntimeError):
        print('千川临时预览未更新，请核对配置、授权、账户归属、日期和金额。')
        return 1


if __name__ == '__main__':
    raise SystemExit(main())
