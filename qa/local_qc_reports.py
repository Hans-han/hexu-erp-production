import full_runtime
"""Local-only Qianchuan acceptance. Never join payer-level totals to account rows."""
import base64
from contextlib import contextmanager
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
import hashlib
import json
import os
from pathlib import Path
import re
import stat
import tempfile
from unittest.mock import patch

import agent_feed
import agent_read
import live_compact_ads
import qc_daily_mapping
import qc_workbook

ROOT = Path(__file__).resolve().parents[1]
PRIVATE = ROOT / 'data' / 'jky-private'
# This particular customer workbook was previously supplied to configure the ERP.
# Never implicitly select another file (or another customer) by filename alone.
ORIGINAL = '8876569f147c97994ab8dbf98a68467ed14175a85e520ff587c3c4c9058a80c4'
START, END = '2026-11-25', '2026-12-24'
ACCOUNT_KEYS = ('advertiser_id','advertiser_name','company_id','customer','cost_cents','mismatch')
OPTIONAL = {
    'bid_cents','bid_grant_cents','roi2_grant_cents','roi2_non_grant_cents','roi2_split_issue',
    'monitor_observed_at','bid_balance_cents','standard_cents','standard_grant_cents',
    'standard_non_grant_cents','promotion_day','promotion_source','promotion_issue',
    'roi2_day','roi2_source','bill_non_grant_mf','bill_grant_mf',
}


def _private(path, limit):
    if not full_runtime.available():
        raise ValueError('仅限本机独立账套')
    directory = path.parent.lstat()
    if not stat.S_ISDIR(directory.st_mode) or directory.st_uid != os.geteuid() or directory.st_mode & 0o077:
        raise ValueError('请使用本人私有目录')
    with open(path,'rb',opener=lambda p,f: os.open(p, f | os.O_NOFOLLOW | os.O_NONBLOCK)) as f:
        info = os.fstat(f.fileno())
        if (not stat.S_ISREG(info.st_mode) or info.st_uid != os.geteuid()
                or info.st_nlink != 1 or info.st_mode & 0o077):
            raise ValueError('报表必须为本人私有文件')
        raw = f.read(limit + 1)
    if not raw or len(raw) > limit:
        raise ValueError('报表大小异常')
    return raw


def _workbook(folder):
    file = folder/'brand-spend.xlsx'
    if file.exists() or file.is_symlink():
        return _private(file,qc_workbook.MAX_BYTES)
    if folder == PRIVATE:
        for path in ROOT.parent.glob('library-read-*/千川日耗(1)(1).xlsx'):
            raw = _private(path,qc_workbook.MAX_BYTES)
            if hashlib.sha256(raw).hexdigest()==ORIGINAL:
                return raw
    return None


def _cents(s):
    if not s:
        return None
    if not re.fullmatch(r'[0-9]{1,12}(?:[.][0-9]{1,2})?',s):
        raise ValueError('日耗精度异常')
    return int(Decimal(s) * 100)


def _brand_rows(text,start,end):
    dates, dates_seen, totals, values = [],set(),{},{}
    for line in text.split('\n'):
        fields = line.split('\t')
        if tuple(fields[:5]) == qc_workbook.HEADER:
            dates = [date.fromisoformat(x).isoformat() for x in fields[5:]]
            if dates_seen.intersection(dates) or len(set(dates)) != len(dates):
                raise ValueError('重复日期')
            dates_seen.update(dates)
            continue
        if len(fields) != len(dates)+5:
            raise ValueError('日耗列数不完整')
        payer,brand = fields[:2]
        summary = bool(qc_workbook.TOTAL.fullmatch(payer))
        for d, cell in zip(dates, fields[5:]):
            if not start <= d <= end:
                continue
            amount = _cents(cell)
            if summary:
                if d in totals:
                    raise ValueError('重复合计行')
                totals[d] = amount
            else:
                if not payer or not brand or not payer.isprintable() or not brand.isprintable():
                    raise ValueError('回款主体或品牌缺失')
                series = values.setdefault((payer,brand),{})
                if d in series:
                    raise ValueError('主体和品牌重复')
                series[d] = amount
    days = []
    for d in sorted(d for d in dates_seen if start <= d <= end):
        amounts = [series[d] for series in values.values() if series.get(d) is not None]
        if not amounts and totals.get(d) in (None, 0):
            continue  # Placeholder date; no explicitly reported account amount.
        if not amounts or sum(amounts) != totals.get(d):
            raise ValueError('日报与合计不符')
        days.append(d)
    if not days:
        return dict(state='missing')
    if sum(totals[d] for d in days) > agent_feed.MAX_SAFE_INT:
        raise ValueError('累计日耗过大')
    return dict(state='ready', start=start, end=end, days=days,
                totals=[totals[d] for d in days],
                rows=[dict(payer=p,brand=b,cents=[s.get(d) for d in days]) for (p,b),s in values.items()])


def _brand_account_report(folder, start, end):
    """Read source status independently from whether any brand can be verified."""
    from qa import fangzhou_days
    if folder != PRIVATE and not fangzhou_days.local(folder) and not (full_runtime.enabled() and folder==full_runtime.folder()):
        return {},dict(state='not_imported')
    if not full_runtime.readable('ads.json'):
        return {},dict(state='not_imported')
    candidates = [folder/name for name in ('daily.json','ads.json')
                  if (folder/name).exists() or (folder/name).is_symlink()]
    mapping = (folder if full_runtime.enabled() else ROOT/'data')/'qc-daily-mapping.json'
    if len(candidates) != 1:
        return {},dict(state='duplicate' if candidates else 'not_imported')
    by_account, by_customer = {}, {}
    mapping_state = 'missing'
    if full_runtime.enabled() and os.getenv('ERP_QC_DAILY_MAPPING','').strip():
        # The scheduled worker and HTTP handler must honor the exact same
        # company and date-bound mapping as the daily accounting report.
        by_account,by_customer,mapping_state=qc_daily_mapping.load_verified()
    elif mapping.exists() or mapping.is_symlink():
        try:
            by_account,by_customer,mapping_state=qc_daily_mapping.verified(_private(mapping, 4*1024*1024))
        except (OSError, ValueError, TypeError, RecursionError):
            mapping_state='invalid'  # Still present verified account amounts.

    try:
        feed=_feed(_private(candidates[0],32*1024*1024),'2000-01-01','2099-12-31')
        feed=fangzhou_days.mount(folder,feed,end)
    except (OSError, KeyError, ValueError, TypeError, OverflowError, ArithmeticError, RecursionError):
        return {},dict(state='invalid')
    available=sorted(feed['days'])
    source=dict(state='ready',first=available[0],last=available[-1])
    days = {}
    for day, rows in feed['days'].items():
        if not start<=day<=end:
            continue
        groups, estimates = {}, {}
        mapped=estimated=known=account_cents=unassigned=mismatches=outside_term=0
        for row in rows:
            amount = row['cost_cents']
            if amount is None:
                continue
            known+=1
            account_cents+=amount
            aid,payer=row['advertiser_id'],row['customer'].strip()
            owner,reason=qc_daily_mapping.resolve(by_account,row,day)
            if owner is not None:
                groups[owner]=groups.get(owner,0)+amount
                mapped+=1
            else:
                unassigned+=amount
                if reason=='conflict':
                    mismatches+=1
                elif reason=='outside_term':
                    outside_term+=1
                elif payer in by_customer and mapping_state!='legacy_unverified':
                    brand=by_customer[payer]
                    estimates[brand]=estimates.get(brand,0)+amount
                    estimated+=1
        if account_cents>agent_feed.MAX_SAFE_INT:
            raise ValueError('品牌日耗累计异常')
        days[day]=(groups,dict(source='account',mapped=mapped,accounts=len(rows),estimated=estimated,
            estimates=estimates,account_cents=account_cents if known else None,known=known,
            unassigned_cents=unassigned if known else None,unknown=len(rows)-known,
            mismatches=mismatches,outside_term=outside_term,mapping_state=mapping_state))
    if not days:
        source['state']='out_of_range'
    return days,source


def _brand_account_days(folder,start,end):
    return _brand_account_report(folder,start,end)[0]


def _combine_brand_days(book, account, start, end):
    sheet_days = set(book.get('days', []))
    days = sorted(sheet_days | set(account))
    if not days:
        return dict(state='missing')
    owners = {(r['payer'], r['brand']): dict(zip(book['days'], r['cents'])) for r in book.get('rows', [])}
    evidence = {d: dict(source='excel') for d in sheet_days}
    totals = dict(zip(book.get('days', []), book.get('totals', [])))
    account_daily={}
    if sum(proof.get('account_cents') or 0 for _,proof in account.values())>agent_feed.MAX_SAFE_INT:
        raise ValueError('批次账户日报累计过大')
    for d, (groups, provenance) in account.items():
        if 'account_cents' in provenance:
            account_daily[d]={k:provenance[k] for k in ('account_cents','known','accounts','unassigned_cents','mapped','unknown','mismatches','outside_term','mapping_state') if k in provenance}
        if d in sheet_days:
            continue  # The reconciled original is the only source for that date.
        evidence[d] = provenance
        totals[d] = sum(groups.values()) if groups else None
        for owner, amount in groups.items():
            owners.setdefault(owner, {})[d] = amount
    return dict(state='ready', start=start, end=end, days=days, evidence=evidence,account_daily=account_daily,
                totals=[totals[d] for d in days],
                rows=[dict(payer=p, brand=b, cents=[data.get(d) for d in days])
                      for (p,b),data in owners.items()])


def brand_spend(folder=PRIVATE, start=None, end=None):
    """Only call after authenticating the local administrator."""
    today = datetime.now(timezone(timedelta(hours=8))).date()
    start = start or max(START,(today-timedelta(days=90)).isoformat())
    end = end or today.isoformat()
    folder = Path(folder).absolute()
    book = dict(state='missing')
    try:
        raw = _workbook(folder)
        if raw is not None:
            text = qc_workbook.read_book(base64.b64encode(raw).decode('ascii'))['text']
            book = _brand_rows(text,start,end)
    except (OSError, ValueError, TypeError, OverflowError, ArithmeticError):
        book=dict(state='invalid')
    try:
        account,source = _brand_account_report(folder,start,end)
        result=_combine_brand_days(book,account,start,end)
    except (OSError, KeyError, ValueError, TypeError, OverflowError, ArithmeticError, RecursionError):
        source=dict(state='invalid')
        result=_combine_brand_days(book,{},start,end)  # Keep reconciled Excel even if account source fails.
    result['account_source']=source
    if book['state']=='invalid':
        if result['state']=='missing':
            result['state']='invalid'
        result['workbook_state']='invalid'
    return result


def _unique(pairs):
    data = dict(pairs)
    if len(data) != len(pairs):
        raise ValueError('日报字段重复')
    return data


def _feed(raw, start, end):
    doc = json.loads(raw.decode('utf-8-sig'),object_pairs_hook=_unique)
    if not isinstance(doc,dict) or not isinstance(doc.get('days'),dict):
        raise ValueError('日报结构无效')
    compact = doc.get('source') == 'qianchuan_agent'
    result = dict(version=1,days={})
    if not compact:
        if type(doc.get('version')) is not int or doc['version']!=1:
            raise ValueError('日报版本无效')
        agent_read._check_agent_scope(doc)
        result['agent_id'] = agent_read._normalize_agent_id(doc.get('agent_id',doc.get('agent')))
        if not re.fullmatch('[1-9][0-9]{0,39}', result['agent_id']):
            raise ValueError('无效代理商编号')
    for day,rows in doc['days'].items():
        if not start <= agent_feed._validate_day(day) <= end:
            continue
        if not isinstance(rows,list):
            raise ValueError('日报行格式无效')
        projected = []
        for row in rows:
            if compact:
                if not isinstance(row,list) or len(row)!=len(ACCOUNT_KEYS):
                    raise ValueError('非账户明细')
                # Compact data has no separate bid/grant figures. Do not synthesize them.
                item = dict(zip(ACCOUNT_KEYS,row))
            else:
                if not isinstance(row,dict):
                    raise ValueError('日报行无效')
                item = {k: row[k] for k in ACCOUNT_KEYS}
                for key in OPTIONAL.intersection(row):
                    v = row[key]
                    if key.endswith(('_cents','_mf')):
                        if v is not None:
                            agent_feed._require_safe_cents(v,key)
                    elif not isinstance(v,str) or len(v)>80 or not v.isprintable():
                        raise ValueError('日报附加字段无效')
                    item[key]=v
            projected.append(item)
        if projected:
            result['days'][day]=projected
    if not result['days']:
        raise ValueError('指定范围内没有日报')
    live_compact_ads.project(result)
    return result


@contextmanager
def proxy_feed(private_dir=PRIVATE, start=START, end=None, *, strict=True):
    """Mount one approved read-only export. False asks the caller to use its empty state."""
    from ads import today
    end = end or today().isoformat()
    folder = Path(private_dir)
    if not full_runtime.readable('ads.json'):
        yield False
        return
    paths = [folder/name for name in ('daily.json','ads.json')
             if (folder/name).exists() or (folder/name).is_symlink()]
    if not paths:
        yield False
        return
    if len(paths) != 1:
        if not strict:
            yield False
            return
        raise ValueError('日报来源重复，请仅保留一个版本')
    try:
        feed = _feed(_private(paths[0],32*1024*1024), start, end)
        from qa import fangzhou_days
        feed = fangzhou_days.mount(folder,feed,end)
    except (KeyError, TypeError, ValueError, OSError, RecursionError, OverflowError):
        if not strict:
            yield False
            return
        raise ValueError('本机千川账户报表核验失败') from None
    with tempfile.NamedTemporaryFile(dir=folder,prefix='.qc-', mode='w',encoding='utf8') as report:
        json.dump(feed,report,ensure_ascii=False,allow_nan=False)
        report.flush()
        env = dict(ERP_AGENT_FILE=report.name,ERP_REBATE_AGENT_ID=str(feed.get('agent_id','')))
        with patch.dict(os.environ,env):
            if 'agent_id' in feed:
                yield True
                return
            # The compact report does not expose bid spend. Its account view is
            # valid, but a legacy full-report validator requires both metrics.
            import live_sources
            status = live_sources.status

            def local_status(*args,**kwargs):
                rows = status(*args,**kwargs)
                for row in rows:
                    if row['channel']=='qianchuan_spend':
                        latest = max(feed['days'])
                        row.update(ok=False, state='本机标准及全域快照 · 赠款待核' if latest in feed.get('local_export_times',{}) else '本机全域快照 · 无竞价分项',
                                   as_of=latest, count=len(feed['days'][latest]))
                return rows

            with patch.object(live_sources, 'status', local_status):
                yield True
