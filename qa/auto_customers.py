"""Private order checks from a verified Jackyun export, never from a nickname.

A code on the identical full order is evidence. A code appearing only on a
different order in the same distribution group is a review hint. The returned
summary contains no labels, customer codes, account names or raw order IDs.
"""
from collections import Counter, defaultdict
import os
from pathlib import Path

import order_snapshot
from qa import customer_price_book as book, distribution, distribution_sources as sources


def _empty():
    return dict(candidates=0, groups=0, top_orders=0, alias_only=0, added=0,
                confirmed_entities=0, conflicts=0, code_hints=0, top=[])


def _code(value):
    return (value if book._id(value) and len(value) <= 80 and sources._safe(value)
            and value.strip('0') and value not in ('未分配', '待确认', '无', '默认客户', '散客', '零售客户', '个人买家') else '')


def _index(records):
    siblings = defaultdict(set)
    labels = defaultdict(lambda: [set() for _ in range(4)])
    for key, record in records.items():
        siblings[record['raw_line']['order_no']].add(key)
        group = distribution._identity(record)
        fields = (record['client_code'], record.get('export_client'),
                  record.get('export_entity'), record.get('api_channel'))
        for values, field in zip(labels[group], fields):
            if field:
                values.add(field)
    return siblings, labels


def _combined(keys, records, details, customers):
    """Check every sibling and all existing ERP decisions before taking a code."""
    rows = [records[k] for k in keys]
    groups = {distribution._identity(r) for r in rows}
    if len(groups) != 1:
        return None
    group, = groups
    known = {customers[k] for k in keys if k in customers}
    codes = {r['client_code'] for r in rows}
    clients = {r.get('export_client') for r in rows if r.get('export_client')}
    entities = {r.get('export_entity') for r in rows if r.get('export_entity')}
    if len(known)>1 or len(codes)>1 or len(clients)>1 or len(entities)>1:
        return None
    code = _code(next(iter(codes)))
    # The source customer label can be identical to the buyer's shop login.
    # It must never be reused as a settlement party or a legal name.
    aliases = {group[0], group[1]}
    explicit = [r.get('export_entity') or '' for r in rows]
    original_names = {order_snapshot.customer_display_name(r['raw_line'].get('source_client'))
                      for r in rows} - {'', order_snapshot.UNASSIGNED}
    if len(original_names)>1 or (original_names and clients - aliases - original_names):
        return None
    for k in keys:
        terms = details.get('terms', {}).get(k) or {}
        if not terms.get('linked'):
            continue
        if entities - {terms.get('entity')}:
            return None
        if terms.get('entity') and terms['entity'] not in aliases:
            explicit.append(terms['entity'])
    if code and any(t[0]=='code' and t[1]!=code for t in known):
        return None
    entity = next(iter(entities), '')
    confirmed = bool(entity and entity not in aliases and sources._party(entity)
                     and all(v == entity for v in explicit))
    return group, code, confirmed, bool(clients and clients <= aliases)


def _collect(records, details, checks, customers, conflicts):
    result = _empty()
    siblings, labels = _index(records)
    counts, hints = Counter(), Counter()
    for number, keys in details['groups'].items():
        if not keys or set(keys)!=siblings.get(number) or len(keys)!=len(set(keys)):
            continue
        if any(not checks[k]['identity'] or details['rows'][k]['status']!='9090'
               or details['rows'][k]['gift'] != 0
               or any(details['rows'][k].get(f)!=records[k]['raw_line'].get(f)
                      for f in order_snapshot.COLUMNS) for k in keys):
            continue
        merged = _combined(keys,records,details,customers)
        if merged is None or number in conflicts:
            conflicts.add(number)
            result['conflicts'] += 1
            continue
        group, code, entity, alias = merged
        missing = [k for k in keys if not checks[k]['customer']]
        if not missing:
            result['confirmed_entities'] += int(entity)
            continue
        if not all(sources._safe(v) for v in group):
            continue
        # For new evidence require both matching original amounts and an
        # explicit customer code on every sibling. Never infer quote approval.
        if (code and all(checks[k]['amount'] for k in keys)
                and all(customers.get(k, ('code', code)) == ('code', code) for k in keys)
                and all(sources._safe(records[k]['client_code']) for k in keys)):
            for k in missing:
                customers[k] = ('code',code)
                checks[k]['customer'] = True
            result['added'] += 1
            result['confirmed_entities'] += int(entity)
            continue
        result['alias_only'] += int(alias)
        fields=labels[group]
        if any(len(values)>1 for values in fields):
            continue
        token = distribution._digest(group)
        counts[token] += 1
        if not code and fields[0] and _code(next(iter(fields[0]))):
            hints[token] += 1
    top = [dict(id=k,orders=counts[k],code_hint=bool(hints[k]))
           for k in sorted(counts, key=lambda k:(-counts[k],k))[:5]]
    for i,item in enumerate(top,1):
        item['label']=f'客户组 {i}'
    result.update(candidates=sum(counts.values()),groups=len(counts),
                  top_orders=sum(r['orders'] for r in top),code_hints=sum(hints.values()),top=top)
    return result


def enrich(path, details, checks, customer_ids, conflicts):
    """Enrich in-process only. The normal acceptance projection still checks permissions."""
    if not distribution.local() or not os.getenv('ERP_JKY_ORDERS_FILE'):
        return _empty()
    # The index verifies the snapshot digest, workbook binding and full row identities.
    # An invalid attached source must block the run instead of silencing conflicts.
    records, _ = sources._index(Path(path))
    return _collect(records, details, checks, customer_ids, conflicts) if records else _empty()
