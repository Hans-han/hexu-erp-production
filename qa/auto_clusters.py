"""Read-only clues for the local administrator's unowned-order queue.

The caller must authorize the administrator before asking for this projection.
A channel, account and order type identify a group to inspect, never a sales
grant, a customer contract or proof of a settlement relationship.
"""
from collections import Counter, defaultdict
import os
from pathlib import Path
import sqlite3

import order_snapshot
from qa import distribution, distribution_sources as sources


def _short(value, limit):
    return value if len(value) <= limit else value[:limit-1] + '…'


def _collect(records, orders, routes):
    siblings = defaultdict(set)
    for key, item in records.items():
        siblings[item['raw_line']['order_no']].add(key)

    mapping, labels = {}, {}
    labels_by_group = defaultdict(lambda: (set(),set(),set()))
    for order in orders:
        no = order['order_no']
        route = routes.get(no) or {}
        if (order['state'] != 'exception' or not order['whole']
                or route.get('reason_code') != 'no_owner' or route.get('owner')
                or route.get('user_id') is not None or route.get('proposed_user_id') is not None):
            continue
        lines = order['lines']
        keys = {row['line_id'] for row in lines}
        if not keys or len(lines) != len(keys) or keys != siblings.get(no):
            continue
        # Never project a group from one matching line of a split order, or
        # from an older revision of the same line in a rotated snapshot.
        if any(row.get('order_no') != no or row.get('web_order_no') != order['web_order_no']
               or row.get('ordered_at') != order['ordered_at']
               or row.get('gift') != 0 or row.get('status') != '9090'
               or any(row.get(k) != records[row['line_id']]['raw_line'].get(k)
                      for k in order_snapshot.COLUMNS) for row in lines):
            continue
        identities = {distribution._identity(records[k]) for k in keys}
        if len(identities) != 1:
            continue
        identity, = identities
        if not all(sources._safe(v) for v in identity):
            continue
        group = distribution._digest(identity)
        channel, account, _ = identity
        labels[group] = _short(channel,12) + ' · ' + _short(account,18)
        for values, field in zip(labels_by_group[group], ('client_code','export_client','export_entity')):
            values.update(records[k][field] for k in keys if records[k].get(field))
        if no in mapping:
            raise ValueError('重复订单')
        mapping[no] = group

    conflicts = {group for group, fields in labels_by_group.items() if any(len(f)>1 for f in fields)}
    mapping = {no:group for no,group in mapping.items() if group not in conflicts}
    if not mapping:
        return None
    counts = Counter(mapping.values())
    top = [dict(id=k,label=labels[k],orders=counts[k])
           for k in sorted(counts,key=lambda key: (-counts[key],key))[:5]]
    return dict(groups=len(counts),orders=len(mapping),top_orders=sum(r['orders'] for r in top),top=top), mapping


def groups(path, orders, routes):
    """Optional admin summary. Missing or unverified inputs never block review."""
    if not distribution.local() or not os.getenv('ERP_JKY_ORDERS_FILE'):
        return None
    try:
        records, _ = sources._index(Path(path))
        return _collect(records,orders,routes) if records else None
    except (OSError, sqlite3.Error, ValueError, KeyError, TypeError, IndexError,
            AttributeError, ArithmeticError, RecursionError):
        return None
