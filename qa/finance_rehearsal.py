"""Exercise real sales and finance APIs in a disposable, offline historical replay.

Use a dedicated process. Never install this workspace into a live server. Only the
order rows are real. All customer assignments, prices for the supplier, receipts,
refund checks, tax titles and resulting financial actions are training fixtures.
"""
import json
import os
import secrets
import shutil
import sqlite3
import tempfile
from collections import defaultdict
from contextlib import closing, contextmanager, ExitStack
from datetime import date, timedelta
from pathlib import Path
from unittest.mock import patch
from urllib.parse import urlencode

import order_snapshot as snap
import server
from qa import local_jky_erp as local, local_platform_after as after, local_wms
from qa.full_ledger_flow import CheckFailed, SALES, TestClient, require

PRIVATE = Path(__file__).resolve().parents[1] / 'data' / 'jky-private'
ORDERS = 'orders-partial.sqlite3'
LABEL = '本机演练，模拟凭证，禁止正式开票'


def _copy(source, folder):
    fingerprint = local_wms._private_file(source)
    target = folder / source.name
    with open(source, 'rb', opener=lambda p, f: os.open(p, f | os.O_NOFOLLOW)) as src, \
            open(target, 'xb', opener=lambda p, f: os.open(p, f | os.O_NOFOLLOW, 0o600)) as dst:
        require(os.fstat(src.fileno()).st_ino == fingerprint[2], 'source file replaced')
        shutil.copyfileobj(src, dst, 1024 * 1024)
    require(fingerprint == local_wms._private_file(source) and target.stat().st_size == fingerprint[3],
            'source changed while copying')
    return fingerprint


def _sample(source, exclude):
    # Never use lines flagged by the independently imported refund screen.
    with closing(sqlite3.connect(source.as_uri() + '?mode=ro', uri=True)) as db:
        db.row_factory = sqlite3.Row
        stamp, end = db.execute('SELECT observed_at,end FROM snapshot').fetchone()
        day = date.fromisoformat(end[:10])
        start = (day - timedelta(days=29)).isoformat()
        rows = db.execute("""SELECT * FROM lines AS l WHERE ordered_at>=? AND ordered_at<=?
                 AND status='9090' AND gift=0 AND qty=1 AND web_sub_order_no!=''
                 AND source_salesperson!='' AND sale_cents=source_sale_unit_cents
                 AND sale_cents>100 AND source_shop_key!='' AND source_brand!=''
                 AND sku!='' AND web_order_no!='' AND goods_name!=''
                 AND (SELECT COUNT(*) FROM lines x WHERE x.order_no=l.order_no)=1
                 ORDER BY ordered_at DESC,line_id""", (start, end))
        groups = defaultdict(dict)
        for row in rows:
            if row['line_id'] not in exclude:
                key = tuple(row[k] for k in ('source_salesperson', 'sku', 'spec', 'unit', 'source_brand',
                                             'source_platform', 'sale_cents'))
                groups[key].setdefault(row['order_no'], dict(row))
    group = max(groups.values(), key=len, default={})
    require(len(group) >= 5, 'need five eligible completed orders with the same salesperson, SKU and price')
    return list(group.values())[:5], stamp, start, day.isoformat()


def _assert_isolated(root, source):
    ledger = Path(os.environ['ERP_DB']).resolve()
    require(root in ledger.parents and root in source.resolve().parents and source == local.private_orders()
            and not ledger.samefile(source) and os.environ['ERP_JKY_ORDERS_FILE'] == str(source)
            and os.environ['ERP_LOCAL_CONTEXT'] == 'acceptance' and os.getenv('ERP_FINANCE_REHEARSAL') == '1'
            and not (source.parent / after.FILE).exists(), 'unsafe rehearsal target')
    with closing(sqlite3.connect(ledger.as_uri() + '?mode=ro', uri=True)) as db:
        require(db.execute("SELECT value FROM erp_settings WHERE key='local_jky_ledger'").fetchone()
                == ('acceptance-v1',), 'missing acceptance marker')
        for table in ('sd_lines', 'sd_changes', 'sd_rules', 'sd_titles'):
            require(not db.execute(f'SELECT 1 FROM {table} LIMIT 1').fetchone(), 'expected empty ledger')
    return ledger


def _login(name, password, role):
    client = TestClient()

    def call(path, body=None, expected=200):
        try:
            return client.call(path, body, expected=expected)
        except ValueError as exc:
            # The raw transport error may include unredacted order data.
            status = exc.args[0][1] if exc.args and isinstance(exc.args[0], tuple) else '?'
            step = body['action'] if body and 'action' in body else path.partition('?')[0]
            raise CheckFailed(f'{step} HTTP {status}, expected {expected}') from None

    info = call('/api/login', dict(username=name, password=password))
    require(info.get('local_context') == 'acceptance' and info.get('role') == role, 'unexpected session')
    return call


def _user(admin, role, owner=None):
    name = 'qa-' + role
    password = secrets.token_urlsafe(20)
    admin('/api/staff/credentials', dict(username=name, password=password, operation='create', role=role))
    if owner:
        member, = [s for s in admin('/api/staff')['rows'] if s['name'] == name]
        admin('/api/staff/modules', dict(username=name, version=member['version'],
                                         sales_scope=dict(owner=owner, platforms=[])))
    return _login(name, password, role)


def _exercise(password, ledger, rows, stamp, start, end, stack):
    admin = _login(local.FULL_USER, password, 'admin')
    sale = _user(admin, 'sales', rows[0]['source_salesperson'])
    fin = _user(admin, 'finance')
    ids = [r['line_id'] for r in rows]
    period = '&' + urlencode(dict(start=start, end=end))

    def detail(i):
        return admin(SALES + '?' + urlencode(dict(view='line', line_id=ids[i])))

    def write(user, action, i=None, expected=200, **values):
        if i is not None:
            values['line_id'] = ids[i]
        return user(SALES, dict(action=action, version=detail(0)['version'], **values), expected)

    def summary():
        return fin(SALES + '?view=invoice_summary')

    def confirm(side):
        groups = fin(SALES + '?view=report' + period)['invoice_groups']
        for group in groups:
            if group['side'] == side:
                write(fin, 'invoice_total', confirmed=True,
                      **{k: group[k] for k in ('side', 'number', 'amount', 'fingerprint')})

    def request(title_id, n, expected):
        return write(sale, 'invoice_request', expected=expected, entries=[
            dict(line_id=key, title_id=title_id, kind='专票', note=LABEL) for key in ids[:n]])

    with closing(sqlite3.connect(ledger.as_uri() + '?mode=ro', uri=True)) as db:
        priced, = db.execute('SELECT COUNT(*) FROM sd_lines').fetchone()
    baseline = dict(pending=summary()['counts']['pending']['count'], priced=priced)
    require(not baseline['pending'] and not detail(0)['line'], 'expected new ledger')
    require('核价' in request(1, 1, 400)['error'], 'unpriced submission not blocked')
    client = '本机演练购买方（模拟）'
    amount = rows[0]['sale_cents']

    def price(i):
        return dict(client=client, sku=rows[i]['sku'], brand=rows[i]['source_brand'],
                    platform=rows[i]['source_platform'] or '本机演练渠道',
                    sale=amount, supply=100, freight=0, packing=0, other=0, note=LABEL,
                    signature=detail(i)['live']['signature'], confirm_variance=True)

    stale = bool(detail(0)['live']['stale'])
    if stale:
        require('24 小时' in write(fin, 'line', 0, expected=400, **price(0))['error'],
                'expected the original freshness check')
    # Use exactly the archived acquisition time, never extend the live freshness threshold.
    observed = snap.date_time(stamp)
    stack.enter_context(patch.object(snap, '_now', lambda: observed))
    require(not detail(0)['live']['stale'], 'snapshot already stale at capture')
    write(fin, 'rule', client=client, sku=rows[0]['sku'], sale=amount, supply=100,
          starts=start, ends=end, note=LABEL)
    mismatch = dict(price(0), sale=amount + 1, confirm_variance=False)
    require('与适用客户价目不符' in write(fin, 'line', 0, expected=400, **mismatch)['error']
            and not detail(0)['line'], 'price difference did not prevent automatic pricing')
    for i, row in enumerate(rows):
        write(fin, 'line', i, **price(i))
        saved = detail(i)
        require(saved['totals']['net'] == row['sale_cents'] and saved['totals']['supply_total'] == 100
                and saved['line']['price_source'].startswith('活动价')
                and saved['line']['price_check']['delta'] == 0,
                'source sale differs from rehearsal price')
        write(fin, 'incoming_invoice', i, in_no='QA-IN-' + str(i + 1), incoming=row['goods_name'],
              in_qty=1, in_amount=100, supplier='本机演练供方', confirmed=True)
    confirm('in')
    title = '本机演练购买方有限公司'
    write(fin, 'title', 0, title=title, tax='TEST00000000000001')
    title_id, = [t['id'] for t in detail(0)['titles'] if t['title'] == title]
    require('售后' in request(title_id, 1, 400)['error'], 'missing refund evidence not blocked')

    archive = local.private_orders().parent / after.FILE
    scopes = [{k: r[k] for k in after.IDENTITY[:3]} for r in rows]
    case = dict({k: rows[-1][k] for k in after.IDENTITY}, case_id='QA-REFUND', state='refund_reported',
                observed_day=end, refund_cents=1)
    with open(archive, 'x', opener=lambda p, f: os.open(p, f | os.O_NOFOLLOW, 0o600)) as file:
        json.dump(dict(format=after.FORMAT, method=after.METHOD, observed_at=stamp,
                       rows=[case], verified_orders=scopes), file)
    blocked = request(title_id, 5, 400)['error']
    require('第 5 行' in blocked and '退款' in blocked and not summary()['counts']['pending']['count'],
            'mixed batch must be blocked atomically')
    sent = request(title_id, 4, 200)
    require('请勿重复申请' in request(title_id, 4, 400)['error'], 'duplicate request not blocked')
    inbox = summary()
    require(inbox['counts']['pending']['count'] == inbox['awaiting_receipt'] == 4,
            'finance did not receive four requests')
    ack = [dict(line_id=k) for k in ids[1:4]]
    write(sale, 'invoice_ack', expected=403, entries=ack)
    write(fin, 'invoice_ack', entries=ack)
    write(fin, 'invoice_ack', expected=400, entries=ack)
    write(fin, 'invoice_return', entries=[dict(line_id=ids[1], reason='本机演练，请补交客户凭证')])
    approve = [dict(line_id=k, reuse_incoming=True, review_confirmed=True) for k in ids[2:4]]
    write(sale, 'invoice_batch', expected=403, entries=approve)
    write(fin, 'invoice_batch', entries=approve)
    ready = fin(SALES + '?view=invoice_preflight' + period)
    require((ready['count'], ready['total_cents'], ready['unchecked']) == (2, amount * 2, 0),
            'incorrect preflight count or total')
    write(fin, 'invoice_handoff', 3, reference='QA-REF-4', evidence=LABEL, confirmed=True)
    issue = dict(title_id=title_id, kind='专票', name=rows[3]['goods_name'], amount=amount,
                 out_no='QA-OUT-4', qty=1, confirmed=True)
    write(fin, 'invoice_issued', 3, **issue)
    write(fin, 'invoice_issued', 3, expected=400, **issue)
    confirm('out')
    for user in (admin, sale, fin):
        user('/api/logout', {})
    fresh = _login(local.FULL_USER, password, 'admin')
    statuses = ('pending', 'returned', 'ready', 'issued')
    counts = {status: fresh(SALES + '?view=invoice_pool&status=' + status + period)['total']
              for status in statuses}
    require(set(counts.values()) == {1}, 'invoice pool not persisted')
    for i, status in enumerate(statuses):
        meta = fresh(SALES + '?' + urlencode(dict(view='invoice_meta', ids=json.dumps([ids[i]]))))['items'][0]
        require(meta['status'] == status, 'wrong status after login')
    with closing(sqlite3.connect(ledger.as_uri() + '?mode=ro', uri=True)) as db:
        lines = {key: json.loads(value) for key, value in db.execute('SELECT line_id,payload FROM sd_lines')}
        actions = list(db.execute('SELECT actor, action FROM sd_changes ORDER BY id'))
        require(len(lines) == 5 and not lines[ids[4]].get('invoice_request')
                and lines[ids[0]]['invoice_request']['batch'] == sent['batch']
                and lines[ids[1]]['invoice_request']['status'] == 'returned'
                and lines[ids[3]]['invoice']['issued']['amount'] == amount,
                'missing persisted invoice transitions')
        events = [(actor, event) for actor, event in actions if event.startswith('invoice_')
                  and event != 'invoice_total']
        require(events == [('qa-sales', 'invoice_request')] + [('qa-finance', event) for event in
                ('invoice_ack', 'invoice_return', 'invoice_batch', 'invoice_handoff', 'invoice_issued')],
                'missing or duplicate role-specific audit records')
    fresh('/api/logout', {})
    orders = [dict(line_id=key, order_no=rows[i]['order_no'], status=status, amount_cents=amount)
              for i, (key, status) in enumerate(zip(ids, statuses + ('refund_hold',)))]
    return dict(rehearsal=True, observed_at=stamp, start=start, end=end, active_stale=stale,
                baseline=baseline, counts=counts, orders=orders, audit_count=len(actions),
                invoice_batch=sent['batch'], evidence='仅订单行和原单销售金额来自历史快照。购买方、供货价、售后凭证、进销项票和审核均为演练。',
                steps=['缺核价拦截', '价差拦截', '同一价目匹配 5 行，登记模拟进项', '缺售后凭证拦截', '含退款整批拦截',
                       '销售提交 4 行', '财务签收 3 行', '退回 1 行', '审核通过 2 行',
                       '模拟交接回录 1 行', '重复操作及销售越权拦截', '重新登录及数据库复核'])


@contextmanager
def workspace(*, local_rules=False):
    """Yield a local application password and an in-memory, admin-only review report."""
    with tempfile.TemporaryDirectory(prefix='hexu-finance-rehearsal-') as tmp:
        root = Path(tmp).resolve()
        folder = root / 'data' / 'jky-private'
        folder.mkdir(mode=0o700, parents=True)
        original = PRIVATE / ORDERS
        source = folder / ORDERS
        before = _copy(original, folder)
        copy_stat = local_wms._private_file(source)
        exclude = set()
        screen = PRIVATE / 'invoice-web-screen.json'
        if screen.exists():
            local_wms._private_file(screen)
            with open(screen, 'rb', opener=lambda p, f: os.open(p, f | os.O_NOFOLLOW)) as f:
                exclude = {k for match in json.load(f)['matches'] for k in match['lines']}
        sample = _sample(source, exclude)
        with ExitStack() as stack:
            stack.enter_context(patch.object(local, 'ROOT', root))
            stack.enter_context(patch.object(local, 'ORDER_FILE', ORDERS))
            stack.enter_context(patch.object(tempfile, 'tempdir', str(root)))
            with patch('socket.socket.connect', side_effect=AssertionError('network disabled')) as connect, \
                    patch('socket.getaddrinfo', side_effect=AssertionError('DNS disabled')) as resolve:
                password = stack.enter_context(local.workspace(keep=False, full=True, separate=True,
                                                                local_rules=local_rules))
                os.environ['ERP_FINANCE_REHEARSAL'] = '1'
                ledger = _assert_isolated(root, source)
                with patch.object(server, 'application', local.local_app(10180, full=True)):
                    report = _exercise(password, ledger, *sample, stack)
                require(not connect.called and not resolve.called, 'unexpected network attempt')
            yield password, report
        require(not ledger.exists() and local_wms._private_file(source) == copy_stat, 'rehearsal cleanup')
        require(before == local_wms._private_file(original), 'source changed')


if __name__ == '__main__':
    try:
        with workspace() as (_, result):
            print('PASS', result['steps'], result['counts'])
    except CheckFailed as exc:
        raise SystemExit(f'FAIL {exc}') from None
    except Exception as exc:
        import traceback
        line = traceback.extract_tb(exc.__traceback__)[-1]
        raise SystemExit(f'FAIL {type(exc).__name__} in {Path(line.filename).name}:{line.lineno}') from None
