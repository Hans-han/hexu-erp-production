"""Run the complete sales/finance workflow offline against a disposable copy of a private snapshot.

Run with python3 -IB qa/full_ledger_flow.py. Never print customer data or save
test prices, generated invoices, payments or credentials outside the temporary ledger.
"""
import base64
from datetime import timedelta
import io
import json
import os
from pathlib import Path
import sys
from contextlib import closing
import sqlite3
import tempfile
from unittest.mock import patch
from urllib.parse import urlencode
import zipfile

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from qa import local_platform_after as platform_after
from qa.p0_wsgi import TestClient
import server

SALES = '/api/sales-desk'
COLLECTION = '/api/collection-desk'


class CheckFailed(Exception):
    """Only non-sensitive diagnostics can be passed to the console."""


def require(ok, label):
    if not ok:
        raise CheckFailed(label)


def exercise(password):
    from qa import local_jky_erp as local
    client = TestClient()

    def call(path, body=None, expected=200):
        try:
            return client.call(path, body, expected=expected)
        except ValueError as exc:
            # WSGI TestClient exceptions include unredacted request URLs and bodies.
            status = exc.args[0][1] if exc.args and isinstance(exc.args[0], tuple) else '?'
            step = body['action'] if body and 'action' in body else path.partition('?')[0]
            raise CheckFailed(f'{step} HTTP {status}, expected {expected}') from None

    session = call('/api/login', dict(username=local.FULL_USER, password=password))
    require(session.get('role') == 'admin' and session.get('local_context') == 'acceptance',
            'wrong user or ledger')
    require({SALES, COLLECTION} <= set(session['desk_writes']), 'missing desk permissions')
    workflow(call, session['today'])


def workflow(call, today):
    for kind in ('sales', 'payable', 'customer_balance', 'supplier_balance'):
        state = call('/api/trade/orders?source=jackyun&view=finance&q=&offset=0&kind=' + kind)
        require(state.get('state') == 'unconfigured', 'unexpected external finance source')
    require(not call('/api/finance-control')['pending'], 'unexpected approval requests')
    require('clients' in call('/api/finance-control?view=funds'), 'funds setup unavailable')
    require('clients' in call('/api/agency-statements'), 'monthly statements unavailable')
    for account in ('ads/advances', 'ads/deposits', 'credit'):
        require(not call('/api/' + account + '?date=' + today)['rows'], 'unexpected prior customer funds')
    for side in ('ar', 'ap'):
        require(not call('/api/trade/settlements?side=' + side)['rows'], 'unexpected prior entries')
    require(not call(COLLECTION + '?view=balances')['total'], 'non-empty test ledger')
    path = SALES + '?view=source&until=' + today
    snapshot = call(path)['snapshot']
    require(snapshot['state'] == 'ready', 'refresh the private snapshot before testing')
    evidence = call('/api/trade/orders?source=jackyun&view=evidence&scope=all&group=status&until=' + today)
    require(evidence['summary']['orders'] == snapshot['order_count'], 'financial order count differs')
    source = Path(os.environ['ERP_JKY_ORDERS_FILE'])
    with closing(sqlite3.connect(source.as_uri() + '?mode=ro', uri=True)) as db:
        candidates = db.execute("""SELECT DISTINCT order_no FROM lines
            WHERE status='9090' AND qty=1 AND web_order_no!='' AND sale_cents>0
            AND source_shop_key!='' AND web_sub_order_no!=''
            AND source_brand!='' AND source_client!='' AND source_platform!='' LIMIT 100""").fetchall()
    pair = None
    for order_no, in candidates:
        rows = call(path + '&' + urlencode({'q':order_no}))['snapshot']['rows']
        pair = next((r for r in rows if r['status'] == '9090' and r['order_no']
                     and r.get('web_order_no') and r.get('web_sub_order_no')
                     and r.get('source_shop_key') and r['qty'] == 1 and r.get('sale_cents', 0)
                     and r.get('suggestion', {}).get('sale') == r['sale_cents']
                     and r.get('review_issues') and all(r['suggestion'].get(k)
                                                          for k in ('client', 'brand', 'platform', 'sku'))), None)
        if pair:
            break
    require(pair, 'need one completed, single-unit sale with verified shop/parent/child IDs and a pending review')
    key = pair['line_id']
    detail = SALES + '?view=line&' + urlencode(dict(line_id=key))
    period = '&' + urlencode(dict(start=pair['ordered_at'][:10], end=today))

    def write(action, batch=False, expected=200, **values):
        data = dict(action=action, version=call(detail)['version'], **values)
        if not batch:
            data['line_id'] = key
        return call(SALES, data, expected=expected)

    def pool(stage):
        return call(SALES + '?view=invoice_pool&status=' + stage + period)['total']

    def confirm(side):
        report = call(SALES + '?view=report' + period)
        group, = [g for g in report['invoice_groups'] if g['side'] == side]
        write('invoice_total', batch=True, confirmed=True,
              **{k: group[k] for k in ('side', 'number', 'amount', 'fingerprint')})

    review = path + '&pricing=review'
    before = call(review)['snapshot']['total']
    write('invoice_need', invoice_need='special', invoice_token=pair['invoice_token'])
    item = call(detail)
    require(not item['line'] and not pool('pending'), 'intent created an invoice or price')
    hint = item['suggestion']
    sale = pair['sale_cents']
    # This fictitious cost is deliberately independent of actual upstream prices.
    supply = 100
    line = dict(client=hint['client'], brand=hint['brand'], platform=hint['platform'], sku=hint['sku'],
                sale=sale, supply=supply, freight=0, packing=0, other=0, note='临时验收模拟价，已核对规格差异',
                signature=item['live']['signature'], prefill_signature=hint['signature'])
    if item['variance_issues']:
        write('line', confirm_variance=False, expected=400, **line)
    write('line', confirm_variance=True, **line)
    require(call(review)['snapshot']['total'] == before - 1, 'review count did not decrease')
    saved = call(detail)
    require(saved['totals']['net'] == sale and saved['totals']['supply_total'] == supply,
            'purchase and sales amounts did not remain independent')
    require(saved['line']['invoice_kind'] == '专票', 'invoice intent did not follow confirmed price')

    print('PASS 财务读取、双单号、提前标注开票需求、差异复核、核价与待办联动')

    title = '模拟购买方有限公司'
    receipt = dict(in_no='QA-IN-1', incoming=pair['goods_name'], in_qty=1, in_amount=supply)
    write('incoming_invoice', supplier='模拟供方', confirmed=True, **receipt)
    confirm('in')
    write('title', title=title, tax='TEST00000000000001')
    title_id, = [t['id'] for t in call(detail)['titles'] if t['title'] == title]
    request=[dict(line_id=key,title_id=title_id,kind='专票',note='仅本机演练')]
    original_row=call(detail)['live']['row']
    require(original_row.get('platform_after',{}).get('state')=='not_connected'
            and '未同步' in original_row.get('platform_invoice_hold',''), 'missing platform refund warning')
    write('invoice_request',batch=True,entries=request,expected=400)
    require(not pool('pending'),'invoice request escaped unknown platform refund state')
    # The QA runner has asserted scratch source and ledger isolation before this
    # call. Only a deliberately simulated entire-order scope may release it.
    archive=source.parent/platform_after.FILE
    scope={k:original_row[k] for k in platform_after.IDENTITY[:3]}
    with open(archive,'x',opener=lambda p,f:os.open(p,f|os.O_NOFOLLOW,0o600)) as file:
        json.dump(dict(format=platform_after.FORMAT,method=platform_after.METHOD,
            observed_at=str(platform_after.snap._now().replace(microsecond=0)),rows=[],verified_orders=[scope]),file)
    covered=call(detail)['live']['row']
    require(covered['platform_after']['state']=='checked' and not covered['platform_invoice_hold'],
            'simulated complete platform coverage was not recognized')
    print('PASS 平台售后未核实拦截申请，独立模拟完整范围后解除')
    sent=write('invoice_request',batch=True,entries=request)
    inbox=call(SALES + '?view=invoice_summary')
    require(inbox['counts']['pending']['count']==inbox['awaiting_receipt']==1,
            'workbench missing invoice pending review')
    require(pool('pending') == 1, 'missing pending invoice')
    meta_url=SALES+'?'+urlencode(dict(view='invoice_meta',ids=json.dumps([key])))
    coverage_backup=archive.with_suffix('.fixture-offline')
    archive.rename(coverage_backup)
    require(pool('blocked') == 1 and not pool('pending'), 'pending invoice escaped feed outage')
    write('invoice_ack',batch=True,entries=[dict(line_id=key)],expected=400)
    blocked_meta=call(meta_url)['items'][0]
    require(blocked_meta['status']=='blocked' and '未同步' in blocked_meta['hold'],
            'missing refund warning after submission')
    coverage_backup.rename(archive)
    write('invoice_ack',batch=True,entries=[dict(line_id=key)])
    meta=call(meta_url)['items'][0]
    require(meta['invoice_request']['batch']==sent['batch'] and meta['status']=='pending'
            and meta['timeline'][-1]['label']=='财务签收'
            and call(SALES+'?view=invoice_summary')['awaiting_receipt']==0, 'missing finance receipt')
    write('invoice_ack',batch=True,entries=[dict(line_id=key)],expected=400)
    verified=json.loads(archive.read_text())
    now=platform_after.snap._now()
    refund=dict(scope,web_sub_order_no=original_row['web_sub_order_no'],case_id='QA-PARTIAL',
                state='refund_reported',observed_day=str(now.date()),refund_cents=1)
    approval=[dict(line_id=key,reuse_incoming=True,review_confirmed=True)]
    for changed in (dict(verified,observed_at=str(now-timedelta(hours=7))),dict(verified,rows=[refund])):
        archive.write_text(json.dumps(changed))
        require(pool('blocked') == 1 and not pool('pending'), 'post-ack change did not block approval')
        write('invoice_batch',batch=True,entries=approval,expected=400)
        require(not pool('ready'),'approval survived an unverified refund')
    archive.write_text(json.dumps(verified))
    print('PASS 签收后售后资料过期、部分退款均阻止审核')
    write('invoice_batch',batch=True,entries=approval)
    print('PASS 财务收到申请、签收回执、阻止重复签收、沿用已登记进项审核')
    require(pool('ready') == 1, 'missing approved invoice')
    ready = call(SALES + '?view=invoice_preflight' + period)
    require((ready['count'], ready['total_cents'], ready['unchecked']) == (1, sale, 0), 'invoice preflight')
    workbook = write('tax_export', batch=True, seller='模拟销售方', confirmed=True,
                     mode='reference', template='', entries=[dict(line_id=key, unit='件', rate='13')])
    require(workbook['total_cents'] == sale and workbook['draft'], 'expected draft with missing tax code')
    with zipfile.ZipFile(io.BytesIO(base64.b64decode(workbook['content']))) as book:
        require('xl/worksheets/sheet2.xml' in book.namelist(), 'missing tax workbook details')
    archive.rename(coverage_backup)
    require(pool('blocked') == 1 and not pool('ready'), 'ready invoice escaped feed outage')
    held=call(detail)['line']
    require(held['invoice_status']=='需复核' and any('未同步' in flag for flag in held['invoice']['flags']),
            'order and invoice pool disagree on missing coverage')
    write('invoice_handoff', reference='QA-REF-1', evidence='临时验收交接', confirmed=True,expected=400)
    coverage_backup.rename(archive)
    write('invoice_handoff', reference='QA-REF-1', evidence='临时验收交接', confirmed=True)
    require(pool('handoff') == 1, 'missing handoff')
    # The live feed can disappear after financial handoff. It still prevents a
    # NEW handoff, but must not suppress back-recording an actual issued invoice.
    archive.rename(coverage_backup)
    require(pool('handoff') == 1 and call(meta_url)['items'][0]['status']=='handoff',
            'handoff missing from back-entry queue after feed outage')
    require('未同步' in call(detail)['live']['row']['platform_invoice_hold'],'missing outage check')
    write('invoice_issued', title_id=title_id, kind='专票', name=pair['goods_name'],
          amount=sale, out_no='QA-OUT-1', qty=1, confirmed=True)
    coverage_backup.rename(archive)
    confirm('out')
    require(pool('issued') == 1, 'missing issued invoice')
    print('PASS 进项整票核对、抬头、申请、审核、批量开票预检、Excel 草稿、交接和回录')

    require(not call(COLLECTION + '?view=balances')['total'], 'invoicing incorrectly created debt')
    require(call(COLLECTION + '?view=candidates')['total'] == 1, 'missing receivable candidate')
    company = '模拟销售方'
    write('receivable', bill='QA-AR-1', company=company, issued=today, days=15, confirmed=True,
          evidence='模拟未收凭据', amount=sale, received=0)
    bills = COLLECTION + '?' + urlencode(dict(origin='销售对账'))
    entry, = call(bills)['rows']
    require(entry['balance'] == sale, 'incorrect outstanding balance')
    payment = dict(action='collect', item=entry['item'], version=entry['version'],
                   ref='QA-PAY-1', payer=hint['client'], payee=company, paid_on=today,
                   amount=sale, evidence='模拟银行流水', confirmed=True)
    call(COLLECTION, payment)
    call(COLLECTION, payment, expected=409)
    paid, = call(bills)['rows']
    require(paid['balance'] == 0 and paid['received'] == sale and call(detail)['received'] == sale,
            'receipt did not reconcile')
    require(not call(COLLECTION + '?view=candidates')['total'], 'paid row remains a candidate')
    print('PASS 应收候选、应收确认、模拟收款核销、重复提交拦截、销售单回读')

    # Keep the refund, physical return, invoice correction and cash independent.
    require(sale > 1, 'need a positive fractional refund case')
    refund = min(100,sale-1)
    settlement = dict(kind='仅退款',state='已确认',ticket=0,day=today,qty=1,refund=refund,
                      note='仅本机验收，不涉及退货',reference='QA-ONLY-REFUND')
    write('after', **settlement)
    write('after', expected=400, **settlement)
    after = call(detail)
    invoice=after['line']['invoice']
    require(after['totals']['net']==sale-refund and after['totals']['refund']==refund
            and after['totals']['in_qty']==0 and after['totals']['out_qty']==0,
            'refund changed physical quantities or duplicated financial impact')
    require(invoice['issued']['amount']==sale and invoice['review'] and not invoice.get('credits')
            and after['received']==sale, 'refund rewrote invoice or cash instead of flagging review')
    require(call(bills)['rows'][0]['status']=='需复核', 'cash reconciliation remained active after refund')
    credit = dict(mode='difference',out_no='QA-OUT-1',credit_no='QA-RED-1',amount=refund,qty=0,
                  confirmed=True,evidence='仅本机验收的模拟红字票凭据')
    write('invoice_correct', **credit)
    write('invoice_correct', expected=400, **credit)
    corrected=call(detail)['line']['invoice']
    require(corrected['issued']['amount']==sale and corrected['effective']==dict(amount=sale-refund,qty=1)
            and len(corrected['credits'])==1,'original invoice not preserved or credit applied twice')
    call('/api/logout', {})
    print('PASS 已开票后仅退款不改实物或现金，原发票保留，红字凭据只能冲一次')


def run():
    from qa import local_jky_erp as local
    with patch.object(local, 'ORDER_FILE', 'orders-export.sqlite3'):
        original = local.private_orders()
    raw = original.read_bytes()
    with tempfile.TemporaryDirectory(prefix='hx-finance-check-') as root:
        copy = Path(root) / 'data' / 'jky-private' / original.name
        copy.parent.mkdir(parents=True, mode=0o700)
        copy.touch(mode=0o600)
        copy.write_bytes(raw)
        with patch.object(local, 'ROOT', Path(root)), patch.object(local, 'ORDER_FILE', original.name), \
                patch.object(tempfile, 'tempdir', root), \
                patch('socket.socket.connect', side_effect=AssertionError('network disabled')) as connect, \
                patch('socket.getaddrinfo', side_effect=AssertionError('DNS disabled')) as resolve, \
                local.workspace(keep=False, full=True) as password, \
                patch.object(server, 'application', local.local_app(10180, full=True)):
            ledger = Path(os.environ['ERP_DB'])
            require(Path(root).resolve() in ledger.resolve().parents and local.private_orders() == copy and
                    os.environ['ERP_JKY_ORDERS_FILE'] == str(copy), 'test ledger isolation')
            exercise(password)
            require(not connect.called and not resolve.called, 'unexpected network attempt')
        require(not ledger.exists() and copy.read_bytes() == raw, 'temporary ledger cleanup or source mutation')
    require(original.read_bytes() == raw, 'source changed during test')
    print('PASS 临时账本已清除，原始订单快照未变，无外联')


if __name__ == '__main__':
    try:
        run()
    except CheckFailed as exc:
        raise SystemExit(f'FAIL {exc}') from None
    except Exception as exc:
        # Do not leak an order identifier or customer record through a traceback.
        import traceback
        line = traceback.extract_tb(exc.__traceback__)[-1]
        raise SystemExit(f'FAIL {type(exc).__name__} in {Path(line.filename).name}:{line.lineno}') from None
