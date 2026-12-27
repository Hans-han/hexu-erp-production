"""Local manager-only owner evidence. Never use a suggestion as a sales grant.

The authorized projection calls summary() on the full order set. Only the
original order seller and a confirmed, current ERP attribution may drive an
assignment. The account mapping and platform checks remain in auto_dispatch.
"""
from collections import Counter, defaultdict
from contextlib import closing
from functools import lru_cache
import os
from pathlib import Path
import sqlite3
import unicodedata

import order_snapshot as snap
from qa import distribution, distribution_sources, local_owner_review, local_wms


def valid_owner(value):
    if not isinstance(value, str) or not value.isprintable() or value != value.strip() or len(value) > 120:
        return False
    normal = unicodedata.normalize('NFKC',value).casefold()
    return normal not in ('',snap.UNASSIGNED,'未分配','未知','待分配','未提供','待核','负责人待核','销售待核',
                          '暂无','未设置','无','-','--','—','0','null','none','unknown','n/a','共享订单池') and not any(
                              mark in normal for mark in ('*','•','...'))


@lru_cache(maxsize=1)
def _history(identity):
    """Only the active sealed snapshot. Do not mix tenants or read archived ledgers."""
    path = identity[0]
    by_channel, by_client = defaultdict(set), defaultdict(set)
    with closing(sqlite3.connect(path.as_uri()+'?mode=ro&immutable=1',uri=True)) as db:
        db.execute('PRAGMA trusted_schema=OFF')
        db.execute('PRAGMA query_only=ON')
        if not db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='crm'").fetchone():
            return None
        for channel, code, owner, day, number in db.execute("""
                SELECT l.source_shop_key,c.code,l.source_salesperson,l.ordered_at,l.order_no
                FROM lines AS l JOIN crm AS c USING(line_id)
                WHERE l.source_salesperson>'' AND l.status='9090' AND l.gift=0
                AND l.source_shop_key>'' AND l.ordered_at>''"""):
            if not valid_owner(owner):
                continue
            by_channel[channel].add(owner)
            if code and code != '0':
                by_client[channel,code].add((day,number,owner))
    if identity != local_wms._private_file(path):
        raise ValueError('订单来源已更新')
    return dict(by_channel),dict(by_client)


def _groups(orders, sources, history, reviewed):
    counts, labels, customers = Counter(), defaultdict(set), defaultdict(set)
    prior, clients = history or ({},{})
    hints, confirmed = Counter(), 0
    for order in orders:
        rows = order['lines']
        if not rows or not order.get('whole'):
            continue
        # The management report can contain earlier, non-authorizing reviews.
        # Only count a still-current, complete and unanimous review.
        recorded = [reviewed.get(r['line_id']) for r in rows]
        if all(v and valid_owner(v['owner']) and v['token']==snap.prefill_signature(r)
               for r,v in zip(rows,recorded)) and len({v['owner'] for v in recorded}) == 1:
            confirmed += 1
            continue
        if any(recorded) or any(valid_owner(r.get('source_salesperson')) for r in rows):
            continue
        keys = {r.get('source_shop_key') for r in rows}
        if len(keys)!=1 or not all(keys):
            continue
        channel, = keys
        items = [sources.get(r['line_id']) for r in rows]
        if any(not item or any(item['raw_line'].get(k)!=row.get(k) for k in snap.COLUMNS)
               for item,row in zip(items,rows)):
            continue
        counts[channel]+=1
        labels[channel].update(i['channel'] for i in items)
        codes={item['client_code'] for item in items}
        customers[channel].update(code for code in codes if code and code!='0')
        if len(codes)!=1 or not all(codes):
            continue
        code,=codes
        owners={person for when,no,person in clients.get((channel,code),())
                if when<order['ordered_at'] and no!=order['order_no']}
        if len(owners)==1:
            # A single operator is not proof of an exclusive customer assignment.
            # Suppress proposed names if any later transaction shows a different seller.
            owner,=owners
            if all(who==owner for _,_,who in clients[channel,code]):
                hints[owner]+=1
    channels=[]
    for channel,n in counts.most_common(10):
        names=labels[channel]
        label=distribution_sources._safe(next(iter(names))) if len(names)==1 else ''
        channels.append(dict(label=label or '渠道待核',orders=n,customers=len(customers[channel]),
                             prior_owners=len(prior.get(channel,())) if history is not None else None))
    return dict(channels=channels, candidates=sum(hints.values()), reviewed=confirmed,
                suggestions=[dict(owner=k,orders=n) for k,n in hints.most_common(10)])


def summary(db, orders, routes):
    """Aggregate exclusively for the authorized administrator, with no order IDs."""
    if not distribution.local():
        raise PermissionError
    unbound, missing = Counter(), []
    for order in orders:
        route = routes.get(order['order_no']) or {}
        if order['state']!='exception' or route.get('user_id') is not None:
            continue
        if route.get('reason_code')=='no_account' and valid_owner(route.get('owner')):
            unbound[route['owner']]+=1
        if route.get('reason_code')=='no_owner':
            missing.append(order)
    out=dict(unassigned=len(missing), unbound=[dict(owner=k,orders=n) for k,n in unbound.most_common(20)],
             channels=[],candidates=None,reviewed=0,suggestions=[])
    if not missing or not os.getenv('ERP_JKY_ORDERS_FILE'):
        return out
    try:
        path=distribution_sources._path(Path(os.environ['ERP_JKY_ORDERS_FILE']))
        identity=local_wms._private_file(path)
        source,_=distribution_sources._index(path)
        history=_history(identity)
        groups=_groups(missing,source,history,local_owner_review.latest(db))
        if identity==local_wms._private_file(path):
            out.update(groups)
            if history is None or not source:
                out['candidates']=None
    except (ValueError,KeyError,OSError,sqlite3.Error,TypeError,ArithmeticError,AttributeError,RecursionError):
        pass  # Optional clues cannot change entitlement or obstruct the exception desk.
    return out
