"""Read-only scoped audience for the approved local Qianchuan snapshot."""
from collections import defaultdict
import os

import ads
import agent_read
import live_compact_ads
import staff_scope


def _source(*, strict=False):
    if os.getenv('ERP_LOCAL_CONTEXT')!='acceptance':
        raise PermissionError('仅用于本地验收')
    try:
        docs = live_compact_ads.project(agent_read.load())['days']
    except (ValueError, OSError, TypeError, KeyError):
        if strict:
            raise
        return {}, {}
    owners=defaultdict(set)
    company_ids=defaultdict(set)
    uncertain=set()
    first={}
    days={}
    for day,rows in sorted(docs.items()):
        for key,_,company,customer,amount,mismatch in rows:
            if mismatch or not customer or not customer.isprintable() or customer!=customer.strip() or len(customer)>150:
                uncertain.add(key)
                continue
            owners[key].add((company,customer))
            company_ids[customer].add(company)
            first.setdefault(key,day)
            days.setdefault(day,{})[key]=(customer,amount)
    latest=docs[max(docs)] if docs else []
    roster={key:(name,first[key]) for key,_,_,name,_,_ in latest
            if key not in uncertain and len(owners[key])==1 and len(company_ids[name])==1}
    return roster, days


def seed_catalog(db):
    """Register confirmed immutable roster metadata, not spend, balances or wallets."""
    roster,_=_source()
    for key,(name,day) in roster.items():
        if db.execute("SELECT 1 FROM ad_accounts WHERE account_id=?",(key,)).fetchone():
            continue
        db.execute("INSERT OR IGNORE INTO ad_clients(client) VALUES(?)",(name,))
        db.execute("""INSERT OR IGNORE INTO ad_accounts(account_id,client,wallet_id,product,start_date)
                      VALUES(?,?,'','巨量千川',?)""",(key,name,day))
    return len(roster)


def read(db, uid, day):
    if not staff_scope.active(db,uid):
        raise PermissionError('仅限有范围限制的投放账号')
    date=ads.asday(day) if day else ads.today()-ads.DAY
    source='本机千川账户快照'
    if date>=ads.today():
        return dict(day=date.isoformat(),rows=[],source=source,report_state='open_day')
    try:
        roster,days=_source(strict=True)
    except (ValueError, OSError, TypeError, KeyError):
        return dict(day=date.isoformat(),rows=[],source=source,report_state='source_error')
    if not days:
        return dict(day=date.isoformat(),rows=[],source=source,report_state='no_source')
    params=dict(uid=uid,day=date.isoformat())
    matches=db.execute(f"""SELECT a.client,a.account_id,a.product,a.start_date FROM ad_accounts a
                           WHERE a.start_date<=:day AND {staff_scope.VISIBLE} ORDER BY a.client,a.account_id""",params)
    rows=[]
    withheld=False
    first=date.replace(day=1).isoformat()
    for client,key,product,start in matches:
        current=roster.get(key)
        if not current or current[0]!=client:
            withheld=True
            # Ownership changed, is contested or not present in this import.
            continue
        lower=max(start,first)
        known={d:v for d,values in days.items() if lower<=d<=params['day']
               and (hit:=values.get(key)) and hit[0]==client and (v:=hit[1]) is not None}
        span=(date-ads.asday(lower)).days+1
        rows.append(dict(client=client,account_id=key,product=product,start_date=start,
                         daily_cents=known.get(params['day']),month_cents=sum(known.values()) if known else None,
                         reported_days=len(known),missing_days=span-len(known)))
    return dict(day=params['day'],rows=rows,source=source,report_state=(
        'scope_changed' if withheld else 'no_rows' if not rows else 'reported' if any(r['daily_cents'] is not None for r in rows) else 'unreported'))
