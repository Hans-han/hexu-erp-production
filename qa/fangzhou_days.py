"""Local acceptance overlay for daily live, product and standard reports.

Usage: python -m qa.fangzhou_days <private validation directory> LIVE GOODS STANDARD
Multiple triples are supported. Raw ads.json remains unchanged. Include the last
day of ads.json in the first import so the channel sum can be checked by account.
"""
import argparse
from datetime import date, datetime, timedelta, timezone
import fcntl
import json
import os
from pathlib import Path
import re
import tempfile

import agent_feed
import agent_read
import live_compact_ads
from qa import fangzhou_spend_import, local_qc_reports as qc

FILE = 'fangzhou-promotions.json'
TZ = timezone(timedelta(hours=8))
FIELDS = ('live_cents', 'goods_cents', 'standard_cents')
WINDOW = timedelta(minutes=15)


def local(folder):
    source = os.getenv('ERP_JKY_ORDERS_FILE')
    return (os.getenv('ERP_LOCAL_CONTEXT') == 'acceptance' and os.getenv('ERP_FULL_SUITE') != '1'
            and source and Path(source).parent == folder)


def _observed(path):
    match = re.search(r'账户列表-(\d{13})(?:_\d+)?(?: \(\d+\))?\.xlsx$', path.name)
    if not match:
        raise ValueError('请使用带导出时间的方舟原始文件名')
    return datetime.fromtimestamp(int(match[1])//1000, TZ)


def _read_doc(folder):
    path = folder / FILE
    if not path.exists() and not path.is_symlink():
        return None
    return json.loads(qc._private(path, 32*1024*1024), object_pairs_hook=qc._unique)


def _window(part, day):
    start, end = (datetime.fromisoformat(part[k]) for k in ('observed_from', 'observed_to'))
    if (start.tzinfo != TZ or end.tzinfo != TZ or start.date().isoformat() < day or
            end < start or end > datetime.now(TZ) + timedelta(minutes=5) or end-start > WINDOW
            or start.date() != end.date()):
        raise ValueError('三份报表导出时间不在同一核对窗口')
    return start, end


def combine(base, doc):
    """Use exactly the confirmed roster. Reject omissions and changed owners."""
    days = dict(base['days'])
    anchor = max(days)
    if ('agent_id' in base or not isinstance(doc, dict) or not isinstance(doc.get('days'), dict)
            or not re.fullmatch(r'[1-9][0-9]{0,39}', doc.get('agent_id','')) or anchor not in doc['days']):
        raise ValueError('请提供与现有千川账户快照重合的一天')
    baseline = {row['advertiser_id']: row for row in days[anchor]}
    times = {}
    for day, part in sorted(doc['days'].items()):
        agent_feed._validate_day(day)
        if day < anchor:
            raise ValueError('不可替换历史广告账套')
        _window(part, day)
        accounts = part['accounts']
        if not isinstance(accounts,dict) or accounts.keys() != baseline.keys():
            raise ValueError('账户范围与现有本机账套不符')
        rows = []
        for aid, r in accounts.items():
            prev = baseline[aid]
            if (prev['mismatch'] or r['company_id'] != prev['company_id'] or
                    not all(isinstance(r[k],str) and r[k].strip() for k in ('customer','name'))):
                raise ValueError('广告账户归属发生变化，需先复核')
            for k in FIELDS:
                agent_feed._require_safe_cents(r[k], k)
            full = r['live_cents'] + r['goods_cents']
            agent_feed._require_safe_cents(full+r['standard_cents'], '推广总消耗')
            if day == anchor and full != prev['cost_cents']:
                raise ValueError('全域分项与原始日表核对不符')
            rows.append(dict(advertiser_id=aid, advertiser_name=r['name'], company_id=r['company_id'],
                             customer=r['customer'], mismatch=False, cost_cents=full,
                             local_fangzhou_day=day, **{k:r[k] for k in FIELDS}))
        days[day] = rows
        times[day] = {k: part[k] for k in ('observed_from', 'observed_to')}
    result = dict(base, days=days, local_export_times=times)
    live_compact_ads.project(result)
    return result


def mount(folder, base, end):
    if not local(folder):
        return base
    doc = _read_doc(folder)
    if not doc:
        return base
    result = combine(base, doc)
    for key in ('days', 'local_export_times'):
        result[key] = {d:v for d,v in result[key].items() if d<=end}
    return result


def publish(folder, batches):
    if (not local(folder) or folder.resolve()!=folder or (folder/'daily.json').exists()
            or not (folder/'orders-partial.sqlite3').is_file()):
        raise ValueError('仅限同一本机验收账套')
    with (folder/'ads.json').open('rb') as guard:
        fcntl.flock(guard, fcntl.LOCK_EX)
        original = qc._private(folder/'ads.json', 32*1024*1024)
        base = qc._feed(original, '2000-01-01', '2099-12-31')
        doc = _read_doc(folder)
        for triple in batches:
            parsed = fangzhou_spend_import.read(*triple)
            when = [_observed(x) for x in triple]
            if doc is None:
                doc = dict(agent_id=parsed['agent_id'], days={})
            if doc['agent_id'] != parsed['agent_id']:
                raise ValueError('代理账户发生变化')
            for day, group in parsed['days'].items():
                part = dict(observed_from=min(when).isoformat(), observed_to=max(when).isoformat(), accounts=group)
                prior = doc['days'].get(day)
                if prior and prior != part:
                    if (_window(part,day)[0] <= _window(prior,day)[1]
                            or prior['observed_from'][:10] != day):
                        raise ValueError('不可用较早或重叠的数据替换，也不可改写已结日期')
                doc['days'][day] = part
        combine(base,doc)
        if _read_doc(folder)==doc:
            return
        target = folder/FILE
        tmp = None
        try:
            with tempfile.NamedTemporaryFile(dir=folder, mode='w', encoding='utf-8', delete=False) as out:
                tmp = Path(out.name)
                json.dump(doc, out, ensure_ascii=False, separators=(',',':'), allow_nan=False)
                out.flush()
                os.fsync(out.fileno())
            if target.exists():
                with tempfile.NamedTemporaryFile(dir=folder, prefix='fangzhou-history-promotion-',suffix='.json',delete=False) as backup:
                    backup.write(qc._private(target,32*1024*1024))
                    backup.flush()
                    os.fsync(backup.fileno())
            os.replace(tmp, target)
        finally:
            if tmp is not None:
                tmp.unlink(missing_ok=True)


def reference(snapshot, feed):
    """All-account, all-promotion denominator. Never allocate a group cost to each member."""
    day = snapshot['day']
    meta = feed.get('local_export_times',{}).get(day)
    if not meta or not snapshot.get('rows') or not snapshot['first_rows'] or not snapshot['quality_rows']:
        return None
    start,end = _window(meta,day)
    captured = datetime.fromisoformat(snapshot['captured_at'])
    if captured.tzinfo != TZ or captured.date().isoformat()<day:
        return None
    if min(start,captured).date().isoformat()==day and (
            max(end,captured).date().isoformat()!=day or max(end,captured)-min(start,captured)>WINDOW):
        return None
    rows = feed['days'][day]
    budgets = {}
    parts = dict.fromkeys(FIELDS,0)
    for row in rows:
        aid = row['advertiser_id']
        if (row.get('local_fangzhou_day')!=day or row['mismatch'] or aid in budgets
                or row['cost_cents']!=row['live_cents']+row['goods_cents']):
            return None
        for k in FIELDS:
            agent_feed._require_safe_cents(row[k], k)
            parts[k] += row[k]
        budgets[aid] = row['cost_cents']+row['standard_cents']
    total = sum(parts.values())
    agent_feed._require_safe_cents(total,'推广总消耗')
    if not total:
        return None
    # Grouped rows remain indivisible in the UI. Reject spend in excess of
    # the available budget, including when the same account occurs in two groups.
    tagged = 0
    for material in sorted(snapshot['rows'],key=lambda m:m['account_id'].count(',')):
        ids = material['account_id'].split(',')
        if any(a not in budgets for a in ids):
            return None
        remaining = material['cost_cents']
        tagged += remaining
        for aid in ids:
            used = min(remaining, budgets[aid])
            remaining -= used
            budgets[aid] -= used
        if remaining:
            return None
    if tagged!=snapshot['first_cents']+snapshot['quality_cents']-snapshot['overlap_cents']:
        return None
    return dict(parts, **meta, accounts=len(rows), total_cents=total, full_cents=total-parts['standard_cents'],
                **{k+'_bps':(snapshot[k+'_cents']*10000+total//2)//total for k in ('first','quality')})


def with_reference(folder, snapshot):
    source = Path(os.getenv('ERP_AGENT_FILE',''))
    if not local(folder) or source.parent!=folder or not source.name.startswith('.qc-'):
        return snapshot
    try:
        ref = reference(snapshot, agent_read.load())
    except (KeyError, ValueError, TypeError, OSError, OverflowError):
        ref = None
    return dict(snapshot,promotion_reference=ref) if ref else snapshot


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('folder',type=Path)
    parser.add_argument('files',type=Path,nargs='+')
    args=parser.parse_args()
    if len(args.files)%3:
        parser.error('需要依次提供直播、商品、标准三张表')
    path=args.folder.absolute()
    os.environ.update(ERP_LOCAL_CONTEXT='acceptance',ERP_JKY_ORDERS_FILE=str(path/'orders-partial.sqlite3'))
    publish(path,[args.files[i:i+3] for i in range(0,len(args.files),3)])
