"""Offline end-to-end distribution checks against five real shop histories.

Run python3 -B -m qa.distribution_rehearsal. All identities and agreement
terms are temporary test fixtures. Never report these as verified contracts.
Only counts are printed. No network, live sessions or persistent ERP ledger.
"""
import argparse
from collections import Counter, defaultdict
from contextlib import closing
from datetime import date, timedelta
import json
from pathlib import Path
import secrets
import socket
from unittest.mock import patch
from urllib.parse import urlencode

import server
from qa import distribution_sources, real_finance_evidence
from qa.finance_rehearsal import _login
from qa.full_ledger_flow import CheckFailed, SALES, require
from qa.p0_wsgi import TestClient
from qa.real_finance_check import _workspace

DEFAULT = Path('data/jky-private/validation-20261226/data/jky-private/orders-partial.sqlite3')
API = '/api/local-distribution'
REPLAY = API + '?replay=1'
COUNTS = ('linked', 'priced', 'consistent', 'conflicts')


def _seller(admin, name, *, pool=False, restricted=False):
    password = secrets.token_urlsafe(24)
    admin('/api/staff/credentials', dict(operation='create', username=name, role='sales', password=password))
    if restricted:
        member, = [x for x in admin('/api/staff')['rows'] if x['name'] == name]
        admin('/api/staff/modules', dict(username=name, version=member['version'], modules=['sales']))
    if pool:
        # Match the shared-pool grant in the disposable acceptance ledger only.
        with closing(server.connect()) as db, db:
            grant = db.execute('INSERT INTO staff_order_pool SELECT id FROM erp_users WHERE name=?', (name,))
            require(grant.rowcount == 1, 'shared pool grant failed')
    return _login(name, password, 'sales')


def _no_cost(value):
    if isinstance(value, dict):
        require(not any('cost' in key or 'supply' in key or 'margin' in key for key in value),
                'unexpected financial field for sales')
        for item in value.values():
            _no_cost(item)
    elif isinstance(value, list):
        for item in value:
            _no_cost(item)


def _with_orders(reader, route):
    group = reader(route)
    require(not group['samples'], 'shop detail eagerly returned orders')
    rows = []
    page = 1
    while len(rows) < group['lines']:
        result = reader(route + '&orders=1&size=100&page=' + str(page))
        _no_cost(result)
        require(result['version'] == group['version'] and result['total'] == group['lines']
                and 0 < len(result['samples']) <= 100, 'paged rows out of sync')
        rows.extend(result['samples'])
        page += 1
    require(len(rows) == len({r['line_id'] for r in rows}) == group['lines'], 'duplicate or missing rows')
    return dict(group, samples=rows)


def _proposal(group, source, n, *, approve_packs=False):
    # First day only. Do not read later prices to select a favorable result.
    first = min(row['day'] for row in group['samples'])
    start = (date.fromisoformat(first) + timedelta(days=1)).isoformat()
    end = max(row['day'] for row in group['samples'])
    require(start <= end, 'no subsequent orders for shop')
    amounts = {p['id']: set() for p in group['products'] if not p['issue']}
    checked = set()
    for sample in group['samples']:
        row = source[sample['line_id']]
        require((sample['order_no'], sample['web_order_no'], sample['sku'], sample['day']) ==
                (row['order_no'], row['web_order_no'], row['sku'], row['ordered_at'][:10]),
                'sample does not match original order')
        if sample['day'] != first or sample['product'] not in amounts or row['issues'] or not sample['unit_cents']:
            continue
        if row['packaging_review']:
            if not approve_packs or not row['trade_spec']:
                continue
            checked.add(sample['product'])
        amounts[sample['product']].add(sample['unit_cents'])
    prices = [dict(product=k, cents=next(iter(v)), packaging_confirmed=k in checked)
              for k, v in amounts.items() if len(v) == 1]
    return dict(action='confirm', group=group['id'], version=group['version'],
                client=f'仅本地演练客户{n}', entity=f'仅本地演练结算主体{n}', code=f'QA-ONLY-{n}',
                reference='测试协议，首日样本用于验收，禁止结算', start=start, end=end, prices=prices)


def _check_links(group, proposal, source):
    prices = {p['product']: p['cents'] for p in proposal['prices']}
    checked = {p['product'] for p in proposal['prices'] if p['packaging_confirmed']}
    for row in group['samples']:
        raw = source[row['line_id']]
        if row['day'] < proposal['start'] or raw['client_code']:
            require(not row['client'] and not row['entity'] and row['price_cents'] is None,
                    'agreement leaked outside validity or replaced an original customer')
            continue
        require((row['client'], row['entity']) == (proposal['client'], proposal['entity']),
                'wrong customer or settlement entity')
        if raw['issues'] or row['product'] not in prices:
            require(row['price_cents'] is None, 'applied price without valid evidence')
        else:
            cents = prices[row['product']]
            packaging = not raw['packaging_review'] or row['product'] in checked and bool(raw['trade_spec'])
            require(row['price_cents'] == cents and row['consistent'] ==
                    (packaging and raw['source_sale_unit_cents'] == cents and raw['qty'] * cents == raw['sale_cents'])
                    and row['conflict'] != row['consistent'],
                    'mismatch treated as agreement')


def _linked_views(reader, sample, *, active):
    line_id = sample['line_id']
    line = reader(SALES + '?' + urlencode(dict(view='line', line_id=line_id)))
    current = line.get('distribution')
    if active:
        require(current and all(current[k] == sample[k] for k in ('client', 'entity', 'price_cents', 'state')),
                'line detail does not reflect the agreement')
    else:
        require(not current, 'line detail kept revoked terms')
    for view, args in (('source', dict(until=sample['day'])), ('crosscheck', dict(line=line_id))):
        data = reader(SALES + '?' + urlencode(dict(view=view, q=sample['order_no'], **args)))
        rows = data['snapshot']['rows'] if view == 'source' else data['rows']
        found = [row for row in rows if row['line_id'] == line_id]
        require(len(found) == 1 and found[0].get('distribution') == current,
                f'{view} and detail disagree on distribution')


def _amend_packs(saved, source, n, sales, admin, route):
    draft = _proposal(saved, source, n, approve_packs=True)
    if not any(p['packaging_confirmed'] for p in draft['prices']):
        return saved
    old = saved['agreements'][0]['id']
    draft.update(action='amend', id=old)
    unverified = [dict(p, packaging_confirmed=False) for p in draft['prices']]
    baseline = sales(API, dict(draft, action='preview', prices=unverified))
    require(baseline['consistent'] == saved['consistent'], 'unconfirmed packaging auto-passed')
    preview = sales(API, dict(draft, action='preview'))
    sales(API, draft)
    sales(API, draft, expected=409)
    updated = _with_orders(admin, route)
    require(len(updated['agreements']) == 1 and updated['agreements'][0]['id'] != old
            and updated['agreements'][0]['prices'] == draft['prices']
            and all(preview[k] == updated[k] for k in COUNTS), 'packaging amendment differs from preview')
    _check_links(updated, draft, source)
    for row in updated['samples']:
        if row['price_cents'] is not None and row['conflict']:
            require(row['price_cents'] != row['unit_cents'], 'confirmed package still blocked')
            _linked_views(sales, row, active=True)
    return updated


def _measure(group, start):
    later = [r for r in group['samples'] if r['day'] >= start]
    orders = defaultdict(list)
    for row in later:
        orders[row['order_no']].append(row['consistent'])
    return dict(matched_orders=sum(all(lines) for lines in orders.values()),
                different=sum(r['price_cents'] is not None and r['price_cents'] != r['unit_cents'] for r in later),
                blocked=sum(r['conflict'] and r['price_cents'] is None for r in later),
                missing=sum(r['linked'] and not r['conflict'] and r['price_cents'] is None for r in later),
                **{k: group[k] for k in COUNTS})


def _exercise(path, admin):
    source = distribution_sources.load(path)

    def key(r):
        return r['channel'], r['account'], r['order_type']

    missing = Counter(key(r) for r in source.values() if not r['client_code'] and all(key(r)))
    top = [k for k, _ in missing.most_common(5)]
    require(len(top) == 5, 'need five shops with unlinked orders')
    sales = _seller(admin, 'qa-distributor', pool=True)
    peer = _seller(admin, 'qa-peer', pool=True)
    limited = _seller(admin, 'qa-limited', pool=True, restricted=True)
    private = _seller(admin, 'qa-private')
    for route in (API, REPLAY):
        TestClient().call(route, expected=403)
        limited(route, expected=403)
    require(not private(API)['groups'], 'unassigned seller saw pooled orders')
    replay = sales(REPLAY)
    require(replay == admin(REPLAY), 'replay differs between shared pool and administrator')
    require(all(not item['stores'] for item in private(REPLAY).values()), 'private seller saw pooled replay')
    _no_cost(replay)
    listing = sales(API)
    excluded = [r for r in source.values() if not all(key(r))]
    require(listing['excluded']==len(excluded) and
            listing['excluded_missing']==sum(not r['client_code'] for r in excluded),
            'masked store accounts not reconciled')
    index = {key(g): g for g in listing['groups']}
    mixed = 0
    unsafe = 0
    for shop,g in index.items():
        if not 0 < g['missing_count'] < g['lines']:
            continue
        mixed += 1
        unsafe += g['missing_count']
        detail = sales(API + '?' + urlencode(dict(group=g['id'])))
        require(not detail['agreements'] and detail['can_manage'], 'unexpected agreement in temporary ledger')
        candidate = detail['candidate']
        test = dict(action='preview', group=g['id'], version=detail['version'], start=detail['start'],
                    end=detail['end'], client='错误归属演练', code='', entity='临时演练主体', reference='不保存')
        require('客户编号' in sales(API, test, expected=400)['error'], 'blank code linked to wrong party')
        if candidate:
            require('客户归属' in sales(API, dict(test,code=candidate['code']), expected=400)['error'],
                    'customer evidence bypassed')
            preview = sales(API, dict(test,**candidate))
            require(preview['linked']==g['lines'] and not preview['priced'], 'candidate used as a sale price')
        require(admin(API + '?' + urlencode(dict(group=g['id'])))['version']==detail['version'],
                'candidate trial committed changes')
    require(list(index)[:5] == top, 'top five must be based on unlinked lines only')
    exceptions = API + '?' + urlencode(dict(orders=1, state='异常', size=12))
    page = sales(exceptions)
    require(page == admin(exceptions) and len(page['samples']) == 12
            and page['total'] == sum(g['exceptions'] for g in index.values()), 'exception filter mismatch')
    _no_cost(page)
    require(not private(exceptions)['total'], 'unassigned seller saw exception rows')
    limited(exceptions, expected=403)
    sales(API + '?orders=1&size=101', expected=400)
    sample = page['samples'][0]
    query = exceptions + '&' + urlencode(dict(q=sample['order_no']))
    require(any(r['line_id'] == sample['line_id'] for r in sales(query)['samples']), 'exception lookup')
    counts = Counter()
    packs = Counter()
    for n, shop in enumerate(top, 1):
        route = API + '?' + urlencode(dict(group=index[shop]['id']))
        group = _with_orders(sales, route)
        _no_cost(group)
        require(not group['agreements'] and group['lines'] == len(group['samples'])
                and {r['line_id'] for r in group['samples']} ==
                {k for k, r in source.items() if key(r) == shop}, 'unexpected shop scope')
        proposal = _proposal(group, source, n)
        if n == 1:
            for denied in (private, limited):
                denied(route, expected=403)
                denied(API, proposal, expected=403)
            sales(API, dict(proposal, prices=[dict(product='foreign', cents=100)]), expected=400)
            prices = proposal['prices']
            require(prices, 'first shop has no eligible product')
            sales(API, dict(proposal, prices=[prices[0], prices[0]]), expected=400)
            sales(API, dict(proposal, prices=[dict(prices[0], cents=True)]), expected=400)
            for invalid in ('true', True):
                sales(API, dict(proposal, prices=[dict(prices[0], packaging_confirmed=invalid)]), expected=400)
            changed = [dict(p, cents=p['cents'] + 1) for p in prices]
            mismatch = sales(API, dict(proposal, action='preview', prices=changed))
            require(mismatch['conflicts'] and not mismatch['consistent'], 'one-cent drift not detected')
        preview = sales(API, dict(proposal, action='preview'))
        require(admin(route)['version'] == group['version'], 'preview wrote data')
        sales(API, proposal)
        saved = _with_orders(admin, route)
        require(len(saved['agreements']) == 1 and saved['version'] != group['version']
                and all(saved[k] == preview[k] for k in COUNTS), 'confirmation differs from preview')
        _check_links(saved, proposal, source)
        counts.update(_measure(saved, proposal['start']))
        if n == 1:
            sales(API, proposal, expected=409)
            sales(API, dict(proposal, version=saved['version']), expected=400)
        saved = _amend_packs(saved, source, n, sales, admin, route)
        packs.update(_measure(saved, proposal['start']))
        sample = next((r for r in saved['samples'] if r['consistent']),
                      next(r for r in saved['samples'] if r['linked']))
        detail = SALES + '?' + urlencode(dict(view='line', line_id=sample['line_id']))
        for reader in (admin, sales):
            _linked_views(reader, sample, active=True)
        for other in index:
            if other[:2] == shop[:2] and other != shop:
                separate = sales(API + '?' + urlencode(dict(group=index[other]['id'])))
                require(not separate['agreements'] and not separate['linked'], 'matched another order type')
        cancel = dict(action='revoke', group=group['id'], version=saved['version'],
                      id=saved['agreements'][0]['id'], reason='本地验收结束')
        if n == 1:
            private(detail, expected=403)
            require(not limited(detail).get('distribution'), 'disallowed module leaked through order detail')
            peer(API, cancel, expected=403)
            private(API, cancel, expected=403)
            require(sales(REPLAY) == replay, 'independent replay reused the test agreement')
        (admin if n == 1 else sales)(API, cancel)
        revoked = sales(route)
        require(not revoked['agreements'] and not revoked['linked'] and not revoked['priced'],
                'revoke did not clear links')
        _linked_views(sales, sample, active=False)
    require(counts['consistent'] > 0, 'no agreement price exercised')
    for trial, measured in (('day', counts), ('packs', packs)):
        expected = replay[trial]['totals']
        require(all(v == expected[k] for k, v in measured.items()),
                'live ledger differs from independent replay')
    with closing(server.connect()) as db:
        for table in ('sd_lines', 'sd_titles', 'sd_changes'):
            require(not db.execute(f'SELECT 1 FROM {table} LIMIT 1').fetchone(), 'changed finance state')
    scope = replay['day']['totals']
    return dict(mixed_groups=mixed, protected_lines=unsafe, excluded=len(excluded),
                shops=len(top), lines=scope['lines'], orders=scope['orders'], seed=scope['seed'],
                later=scope['later'], later_orders=scope['later_orders'], day=dict(counts), packs=dict(packs), rolling=replay['rolling']['totals'])


def run(orders):
    # The shared finance harness copies a validated snapshot, binds the refund
    # index to the copy, then uses workspace(keep=False, full=True, separate=True)
    # and TestClient. Include the distribution projection in the frozen inputs.
    inputs = tuple(dict.fromkeys((*real_finance_evidence.INPUTS, distribution_sources.FILE, distribution_sources.PARTIES)))
    with patch.object(socket.socket, 'connect', side_effect=CheckFailed('network request attempted')), \
            patch.object(real_finance_evidence, 'INPUTS', inputs), \
            _workspace(orders.resolve(strict=True)) as (path, admin):
        return _exercise(path, admin)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--orders', type=Path, default=DEFAULT)
    try:
        totals = run(parser.parse_args().orders)
    except CheckFailed as exc:
        raise SystemExit(str(exc)) from None
    print('通过 · 真实订单与临时演练协议，非真实签约率', json.dumps(totals))
