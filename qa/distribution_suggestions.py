"""Read-only support for per-agreement pack suggestions and out-of-time trials.

No protocol is stored here. A historical observed price never becomes an
agreement, and no amount is derived from an unverified unit conversion.
"""
from collections import Counter, defaultdict
from itertools import groupby
from functools import lru_cache

import invoice_names

_STOCK = ('sku', 'goods_name', 'spec', 'unit', 'barcode')
_WARNING = '商品与平台标注的计量或包装有差异，请核实原始规格'


def _stock(row):
    return tuple(row.get(k) for k in _STOCK)


@lru_cache(maxsize=2048)
def _measures(text):
    # Concentrations in promotional titles do not describe a delivered pack.
    labels = invoice_names._measures((text or '').replace('✕','×').replace('✖','×'))
    return frozenset(m for m in labels if '%' not in m)


def _stock_measures(row):
    return _measures(' '.join((row.get('goods_name') or '', row.get('spec') or '')))


def _contradicts(source, observed):
    if not source or not observed:
        return False
    # Rows mention each dose as well as its explicit multiplier. Don't
    # assume that 30 ml x 2 is a single 30 ml or an equivalent 60 ml pack.
    return any(value not in source and not (value.endswith('×1') and
               value[:-2] in source and not any(s.startswith(value[:-1]) for s in source))
               for value in observed)


def title_difference(row):
    """Keep contradictory title evidence separate from a confirmed product."""
    title = _measures(row.get('trade_goods_name'))
    if not title:
        return ()
    stock = _stock_measures(row)
    spec = _measures(row.get('trade_spec'))
    # The platform spec can omit a gift. The title must still be checked
    # against stock, and an explicitly different pack in the spec is unsafe.
    if (_contradicts(stock or spec,title) or
            any('×' in t and t not in spec and any(s.startswith(t.split('×')[0]+'×') for s in spec)
                for t in title)):
        return tuple(sorted(title))
    return ()


def _measure_conflict(row):
    return bool(title_difference(row) or _contradicts(_stock_measures(row), _measures(row.get('trade_spec'))))


def unit_issue(r):
    """Expose only normalized measurements, not free-form marketplace text."""
    title = title_difference(r)
    if title:
        return '平台标题标注 ' + '、'.join(title) + '，请核对商品规格及赠品'
    return _WARNING if _measure_conflict(r) else ''


def _different_pack(a, b):
    """Two incompatible explicit pack sizes must never receive a cross-spec offer."""
    left = _measures(a.get('trade_spec'))
    right = _measures(b.get('trade_spec'))
    return bool(left and right and left!=right)


def _usable(r):
    cents = r.get('source_sale_unit_cents')
    return (all(_stock(r)) and not r.get('issues') and not r.get('identity_issue')
            and type(cents) is int and cents>0 and r['qty']>0 and r['sale_cents']==cents*r['qty']
            and r.get('booked_sale') in (None, cents)
            and (not r.get('packaging_review') or r.get('trade_spec')))


def _source_label(row):
    if row.get('trade_spec'):
        return ' · '.join(x for x in (row.get('trade_sku'), row['trade_spec'], row.get('trade_unit')) if x)
    return '库存规格 '+row['spec']+' · '+row['unit']+'（原单缺平台规格）'


def _track_repeat(samples,r):
    # Multiple lines, split shipments or same-day orders cannot corroborate a price.
    if (r.get('trade_sku') and r.get('trade_spec') and r.get('trade_unit')
            and r.get('order_no') and r.get('web_order_no') and not _measure_conflict(r)):
        samples[0].add(r['ordered_at'][:10])
        samples[1].add(r['order_no'])
        samples[2].add(r['web_order_no'])


def _repeated(samples):
    return all(len(values)>=2 for values in samples)


def _repeat_options(rows,by_id):
    groups=defaultdict(list)
    all_amounts=defaultdict(set)
    families=defaultdict(set)
    for r in rows:
        groups[r['product']].append(r)
        families[_stock(r)].add(r['product'])
        if _usable(r):
            all_amounts[_stock(r)].add(r['source_sale_unit_cents'])
    for key,batch in groups.items():
        p=by_id.get(key)
        if not p or p.get('measurement_warning') or p.get('issue'):
            continue
        samples=(set(),set(),set())
        if (len(families[_stock(batch[0])])!=1 or any(not _usable(r) for r in batch)
                or len(all_amounts[_stock(batch[0])])!=1):
            continue
        for r in batch:
            _track_repeat(samples,r)
        if not _repeated(samples):
            continue
        p['suggestions'].append(dict(source='repeat',agreement_id=None,cents=batch[0]['source_sale_unit_cents'],
                                     lines=len(batch),days=len(samples[0]),orders=len(samples[1]),
                                     source_spec=_source_label(batch[0])))


def attach(products, rows, rules):
    """Append *optional* evidence, strictly scoped to one shop and one agreement.

    Inputs are already filtered to the operator's authorized lines. No agreement
    prices for products outside that scope may be projected. Unassigned shops get
    observations only, never a default party, price or packaging confirmation.
    """
    from qa import distribution as d
    by_id = {p['id']:p for p in products}
    for p in products:
        p['suggestions'] = []
        p.pop('measurement_warning', None)
    if not rows or len({d._identity(r) for r in rows})!=1 or not all(d._identity(rows[0])):
        return
    known = any(r.get('source_client') or r.get('client_code') or r.get('assigned') for r in rows)
    examples = {}
    for r in rows:
        if r['product'] in by_id and all(_stock(r)):
            examples.setdefault(r['product'],r)
    for r in rows:
        if r['product'] in by_id:
            warning = unit_issue(r)
            if warning:
                by_id[r['product']]['measurement_warning'] = warning
    if not rules and not known and not any(r.get('identity_issue') for r in rows):
        _repeat_options(rows,by_id)
    if len(examples)<2 or (not rules and known):
        return

    # Each bucket is restricted to one confirmed party and validity interval.
    # Suppress the whole stock/period on contradictory prices or ownership.
    buckets = defaultdict(lambda:defaultdict(list))
    ambiguous = set()
    valid_rules = {a['id']:a for a in rules if a.get('client') and a.get('entity')}
    for r in rows:
        product = r['product']
        if product not in examples:
            continue
        day = r['ordered_at'][:10]
        active = [a for a in rules if a['start']<=day<=a['end']]
        if rules and len(active)!=1:
            ambiguous.update((a['id'],_stock(r)) for a in active)
            continue
        rule = active[0] if active else None
        key = (rule['id'] if rule else None, _stock(r))
        if rule:
            result = d._match(r, [rule])
            if (rule['id'] not in valid_rules or not result['linked']
                    or (r.get('source_client') and r['source_client']!=rule['client'])):
                ambiguous.add(key)
                continue
        if r.get('identity_issue') or r.get('booked_sale') not in (None,r['source_sale_unit_cents']):
            ambiguous.add(key)
        # A refund excludes that line as evidence, not every clean sale of the product.
        if not _usable(r):
            continue
        if rule and result['conflict']:
            ambiguous.add(key)
        buckets[key][product].append(r)

    for key, variants in buckets.items():
        if key in ambiguous or len(variants)<2:
            continue
        rule = valid_rules.get(key[0])
        amounts = rule['amounts'] if rule else {}
        prices = {r['source_sale_unit_cents'] for batch in variants.values() for r in batch}
        prices.update(amounts[p] for p in variants if p in amounts)
        if len(prices)!=1:
            continue
        value, = prices
        # An explicit agreement wins. An observed price can only come from
        # a prior date and a unique, unambiguous original inventory variant.
        confirmed = [p for p in variants if p in amounts]
        sources = confirmed or [p for p in variants if not examples[p].get('packaging_review')]
        if len(sources)!=1:
            continue
        source_id, = sources
        if by_id[source_id].get('measurement_warning') or by_id[source_id].get('issue'):
            continue
        source = examples[source_id]
        first_day = min(r['ordered_at'][:10] for r in variants[source_id])
        for product, batch in variants.items():
            target = examples[product]
            item = by_id[product]
            if (product==source_id or product in amounts or item.get('issue') or item.get('suggestions')
                    or not target.get('trade_spec') or item.get('measurement_warning')):
                continue
            if _different_pack(source,target):
                item['measurement_warning'] = _WARNING
                item['suggestions'].clear()
                continue
            if not confirmed and min(r['ordered_at'][:10] for r in batch)<=first_day:
                continue
            item['suggestions'].append(dict(agreement_id=key[0], source='agreement' if confirmed else 'history',
                cents=value, source_product=source_id, source_spec=_source_label(source), lines=len(batch)))


def _rolling_shop(rows):
    from qa import distribution as d
    batch = sorted(rows,key=lambda r:(r['ordered_at'],r['order_no'],r['line_id']))
    first = batch[0]
    cutoff = first['ordered_at'][:10]
    seed = {r['order_no'] for r in batch if r['ordered_at'][:10]==cutoff}
    holdout = [r for r in batch if r['order_no'] not in seed]
    # Seeding and extending use only evidence available up to the current
    # close of business. No order can initiate and verify its own price.
    rules = {}
    samples = {}
    prior = defaultdict(set)
    observations = defaultdict(lambda:(set(),set(),set()))
    repeats = {}
    family_ids = defaultdict(set)
    potential_orders = defaultdict(list)
    repeat_hits = 0
    pooled = defaultdict(set)
    invalid = set()
    checked = set()
    risky = set()
    extras = set()
    matches = []
    orders = defaultdict(list)
    strict_orders = defaultdict(list)
    held = 0
    for day, day_rows in groupby(batch,key=lambda r:r['ordered_at'][:10]):
        current = list(day_rows)
        candidates = {}
        for r in current:
            identity = d._identity(r)
            product = r['product']
            token = identity, product
            family = identity, _stock(r)
            family_ids[family].add(product)
            if day==cutoff:
                rules.setdefault(identity,dict(client='',entity='',code='',amounts={},start=cutoff,end='9999-12-31'))
            else:
                if r['order_no'] in seed:
                    continue
                rule = rules.get(identity)
                selected = []
                if rule:
                    approvals = [dict(product=product, packaging_confirmed=True)] if token in checked else []
                    selected = [dict(rule, prices=approvals)]
                m = d._match(r, selected)
                matches.append(m)
                orders[r['order_no']].append(m['consistent'])
                safe = m['consistent'] and token not in risky
                strict_orders[r['order_no']].append(safe)
                # Repeat observations are NOT signed prices. Keep this scenario
                # entirely outside both the strict and pack-review baseline.
                if (token in repeats and len(family_ids[family])==1 and family not in invalid
                        and pooled[family]=={repeats[token]} and _usable(r) and not _measure_conflict(r)):
                    trial=dict(rule,amounts={product:repeats[token]},
                               prices=[dict(product=product,packaging_confirmed=True)])
                    if d._match(r,[trial])['consistent']:
                        repeat_hits+=1
                        safe=True
                potential_orders[r['order_no']].append(safe)
                if token in risky and m['price_cents'] is not None:
                    held += 1
            if (r.get('assigned') or r.get('client_code') or r.get('source_client')
                    or r.get('identity_issue') or r.get('booked_sale') not in (None,r['source_sale_unit_cents'])):
                invalid.add(family)
                continue
            if identity not in rules or not _usable(r):
                if identity in rules:
                    observations[token]=None
                continue
            if observations[token] is not None:
                _track_repeat(observations[token],r)
            prior[token].add(r['source_sale_unit_cents'])
            pooled[family].add(r['source_sale_unit_cents'])
            if product not in rules[identity]['amounts']:
                candidates[token] = r
        # Stage changes so even two variants first seen on the same day cannot
        # become mutual evidence for that day or for an unseen stock family.
        for token,r in candidates.items():
            identity, product = token
            family = identity, _stock(r)
            if len(prior[token])!=1:
                continue
            price, = prior[token]
            if day!=cutoff:
                if family in invalid or pooled[family]!={price} or not r.get('trade_spec'):
                    continue
                if family not in samples:
                    # No cross-variant inference for newly seen stock families.
                    # The exact SKU + pack may be proposed after two separate days;
                    # these are never seeds for another variant.
                    if len(family_ids[family])!=1 or not observations[token] or not _repeated(observations[token]):
                        continue
                    repeats[token]=price
                    continue
                extras.add(token)
            elif family in samples:
                invalid.add(family)
            else:
                samples[family] = r
            if _measure_conflict(r) or _different_pack(samples[family],r) or (identity,samples[family]['product']) in risky:
                risky.add(token)
            if r.get('packaging_review'):
                checked.add(token)
            rules[identity]['amounts'][product] = price
    return dict(account=first['account'],channel=first['channel'],cutoff=cutoff,
            lines=len(batch),orders=len(seed)+len(orders),seed=len(batch)-len(holdout),seed_orders=len(seed),
            later=len(holdout),later_orders=len(orders),matched_orders=sum(map(all,orders.values())),
            blocked=sum(m['linked'] and m['conflict'] and m['price_cents'] is None for m in matches),
            different=sum(m['price_cents'] is not None and not m['consistent'] for m in matches),
            missing=sum(m['linked'] and not m['conflict'] and m['price_cents'] is None for m in matches),
            extra_confirmed=len(extras), extra_safe=len(extras-risky), measurement_groups=len(risky),
            repeat_groups=len(repeats),repeat_hits=repeat_hits,
            repeat_trial_orders=sum(map(all,potential_orders.values())),
            measurement_lines=held, strict_consistent=sum(sum(group) for group in strict_orders.values()),
            strict_matched_orders=sum(map(all,strict_orders.values())), **d._totals(matches))


def rolling(shops):
    """Chronological, in-memory scenario. No user or customer identifiers are fabricated."""
    stores = [_rolling_shop(rows) for rows in shops if rows]
    totals = Counter()
    for store in stores:
        totals.update({k:v for k,v in store.items() if type(v) is int})
    return dict(stores=stores,totals=dict(totals))
