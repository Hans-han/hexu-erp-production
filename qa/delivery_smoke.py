"""Exercise the SIM-0003 staff handoff and a restore, entirely on disposable files.

Run with python3 -B qa/delivery_smoke.py from a source checkout with Node.js.
HTTP('pair') dispatches real ERP requests over private socket pairs. No live
service, browser, vendor credentials or real invoices are needed.
"""
import base64
from contextlib import closing
from decimal import Decimal
import json
import os
from pathlib import Path
import secrets
import shutil
import sqlite3
import subprocess
import sys
from tempfile import TemporaryDirectory
from unittest.mock import patch
from urllib.parse import urlencode

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

ORDER, SKU = 'SIM-0003', 'AA-120'
SUPPLIER, INCOMING = '素植研社（模拟供货方）', '护肤品·净颜洁面 120g'
LEDGER, OUTGOING = '洁面乳 120克装', '氨基酸净颜洁面乳 120g'
IN_NO, OUT_NO = 'SIM-IN-003', '00000000000000000003'


def _entries(node, text, rows):
    # Use the same identifier, unit and amount checks as the staff's Excel import.
    script = """
        import {readFileSync} from 'node:fs'
        import {previewIssued, issuedEntries} from './ui-preview/src/issuedPaste.js'
        const {text,rows}=JSON.parse(readFileSync(0,'utf8'))
        console.log(JSON.stringify(issuedEntries(previewIssued(text, rows),true)))
    """
    result = subprocess.run([node, '--input-type=module', '-e', script], cwd=ROOT,
        input=json.dumps(dict(text=text, rows=rows)), capture_output=True, text=True, timeout=20)
    if result.returncode:
        raise RuntimeError(result.stderr)
    return json.loads(result.stdout)


def _recover(folder):
    import dbtools
    live, backup, recovered = (folder/name for name in ('local.sqlite3','snapshot.sqlite3','restored.sqlite3'))
    with backup.open('xb') as stream:
        dbtools.backup(live, stream)
    with backup.open('rb') as stream:
        dbtools.restore(stream, recovered)
    # Restore publishes a WAL database. Its first ordinary connection creates
    # the WAL sidecars, which a read-only SQLite handle cannot create on macOS.
    with closing(dbtools.readonly(live)) as src, closing(sqlite3.connect(recovered)) as dst:
        dbtools.verify(dst)
        def tables(db):
            return {r[0] for r in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        assert tables(src) == tables(dst)
        for name in tables(src) - {'erp_sessions'}:
            sql = 'SELECT * FROM "' + name.replace('"','""') + '"'
            assert src.execute(sql).fetchall() == dst.execute(sql).fetchall(), name
        assert src.execute('SELECT count(*) FROM erp_sessions').fetchone()[0] == 2
        assert dst.execute('SELECT count(*) FROM erp_sessions').fetchone()[0] == 0
        assert dst.execute('SELECT count(*) FROM finance_objects').fetchone()[0] == 2
        print('备份恢复通过，原库保留 2 个会话，还原库会话 0 个，'
              f'逐表核对 {len(tables(src))-1} 张表及 2 份财务原件。')
    return recovered


def exercise(folder, node):
    import jobs, server
    from business_desks import SALES
    from qa.accept_http import HTTP
    from qa.full_erp import populate
    from test_invoice_export import rows as excel_rows

    server.initialize()
    populate(folder)
    with closing(server.connect()) as db:
        users = {role: dict(username='test_'+role, password=secrets.token_urlsafe(24))
                 for role in ('operations', 'finance')}
        for role, info in users.items():
            server.maintain_user(db, info['username'], info['password'], role)
    with closing(HTTP('pair')) as ops, closing(HTTP('pair')) as fin:
        for role, client in [('operations', ops), ('finance', fin)]:
            assert client.call('/api/login', users[role])['role'] == role

        def get(view, client=fin, **params):
            return client.call(SALES+'?'+urlencode(dict(view=view, **params)))

        def write(action, client=fin, expected=200, **params):
            version = client.call(SALES)['version']
            return client.call(SALES, dict(action=action, version=version, **params), expected=expected)

        source, = get('source', ops, q=ORDER)['snapshot']['rows']
        assert (source['order_no'], source['sku'], source['qty']) == (ORDER, SKU, 3)
        line_id, day = source['line_id'], source['ordered_at'][:10]
        period = dict(start=day, end=day, q=ORDER)

        def stage(status):
            page = get('invoice_pool', status=status, **period)
            assert page['counts'][status] == {'count':1,'total':7800}
            item, = get('invoice_meta', ops, ids=json.dumps([line_id]))['items']
            assert item['status'] == status and item['net'] == 7800
            assert IN_NO not in str(item) and OUT_NO not in str(item)
            return page['rows'][0]

        # The fixture starts with a pending demo request. Return it and submit
        # a fresh application under the actual operations-role session.
        stage('pending')
        write('invoice_return', entries=[dict(line_id=line_id, reason='演练重提，核对抬头')])
        stage('returned')
        title = next(t for t in get('line', line_id=line_id)['titles'] if t['tax'])
        request = dict(line_id=line_id, title_id=title['id'], kind='专票', note='离线演练')
        write('invoice_request', ops, entries=[request])
        assert stage('pending')['invoice_request']['actor'] == users['operations']['username']

        raw = jobs.xlsx(['品名','SKU','货主','规格'], [[INCOMING, SKU, '素植研社', '120g']])
        batch = fin.call(SALES, dict(action='names_match', scope=SUPPLIER, filename='进票核对.xlsx',
                                     content=base64.b64encode(raw).decode()))
        row, = batch['rows']
        product = next(p for p in batch['products'] if p['sku'] == row['options'][0]['sku'])
        assert (product['code'], product['spec']) == (SKU, '120g')
        fin.call(SALES, dict(action='names_save', scope=SUPPLIER, revision=batch['revision'],
                             entries=[dict(row, product=product)], confirmed=True))
        imported, = get('line', line_id=line_id)['alias_options']['imports']
        assert imported['incoming'] == INCOMING and imported['sku'] == product['sku']
        write('alias_review', line_id=line_id, product=product, supplier=SUPPLIER, incoming=INCOMING,
              ledger=LEDGER, outgoing=OUTGOING, reason='演练条码和规格已核对', confirmed=True)
        approval = dict(line_id=line_id, title_id=title['id'], in_no=IN_NO, incoming=INCOMING,
                        in_qty=3, in_amount=4800)
        write('invoice_batch', ops, expected=403, entries=[approval])
        write('invoice_batch', expected=400, entries=[dict(approval, in_amount=4801)])
        stage('pending')
        write('invoice_batch', entries=[approval])
        assert stage('ready')['invoice']['name'] == OUTGOING
        export = get('invoice_excel', **period)
        assert (export['count'], export['total_cents'], export['unchecked']) == (1, 7800, 1)
        headers, cells = excel_rows(export)
        columns = dict(zip(headers, cells))
        assert [columns[k] for k in ('进项发票品名','吉客云库存品名','销售台账品名','下游开票品名')] == [
            INCOMING, source['goods_name'], LEDGER, OUTGOING]
        assert columns['订单号'] == ORDER and Decimal(columns['申请金额（元）']) == 78
        print(f'{ORDER} 已由运营提交、财务复核四方品名。待开票 Excel 1 行，3 件，78.00 元。')

        def verify(side, no, amount):
            group = next(g for g in get('report', **period)['invoice_groups'] if g['side']==side)
            assert (group['number'],group['amount'],group['orders']) == (no,amount,[ORDER])
            params = dict(side=side,number=no,fingerprint=group['fingerprint'],confirmed=True)
            write('invoice_total', expected=400, amount=amount+1, **params)
            write('invoice_total', amount=amount, **params)

        verify('in', IN_NO, 4800)
        assert get('invoice_excel', **period)['unchecked'] == 0
        handoff = dict(line_id=line_id, reference='SIM-HAND-003', evidence='模拟财务交接单', confirmed=True)
        write('invoice_handoff_batch', entries=[handoff])
        handed = stage('handoff')
        assert get('invoice_excel', **period)['count'] == 0
        header, = excel_rows(fin.call(SALES, dict(action='issued_template')))
        issued = jobs.xlsx(header, [[ORDER, SKU, title['title'], '专票', OUT_NO, OUTGOING, 3, '78.00']])
        parsed = fin.call(SALES, dict(action='issued_preview', format='xlsx',
                                      content=base64.b64encode(issued).decode()))
        entries = _entries(node, parsed['text'], [handed])
        assert entries[0]['out_no'] == OUT_NO and entries[0]['amount'] == 7800
        write('invoice_issued_batch', entries=entries)
        write('invoice_issued_batch', expected=400, entries=entries)
        assert stage('issued')['invoice']['issued']['out_no'] == OUT_NO
        verify('out', OUT_NO, 7800)
        result = get('line', line_id=line_id)
        groups = get('report', **period)['invoice_groups']
        assert len(groups) == 2 and all(g['verified'] for g in groups)
        headers, values = excel_rows(get('period_excel', **period))
        statement = dict(zip(headers, values))
        assert statement['销项票号'] == OUT_NO and statement['进项票号'] == IN_NO
        assert statement['进项整票状态'] == statement['销项整票状态'] == '整票金额一致'
        timeline = get('invoice_meta', ops, ids=json.dumps([line_id]))['items'][0]['timeline']
        assert [s['label'] for s in timeline] == ['销售提交','财务审核','登记交接','实票回录']
        assert get('source', ops, q=ORDER)['snapshot']['rows'] == [source]
        assert get('invoice_excel', **period)['count'] == 0
        print('进项整票 48.00 元，销项整票 78.00 元。批量交接、模拟回录、原单回查通过，未重复导出。')
        recovered = _recover(folder)
        with patch.dict(os.environ, ERP_DB=str(recovered)):
            fin.call(SALES, expected=401)
            fin.call('/api/login', users['finance'])
            assert get('line', line_id=line_id)['line'] == result['line']
        print('原会话在还原库失效，财务重新登录后回查一致。全程未调用外部开票接口。')


def main():
    if not __debug__:
        raise RuntimeError('请不要使用 -O，演练需要断言校验')
    node = shutil.which('node')
    if not node:
        raise RuntimeError('请安装 Node.js，以运行员工界面的实票导入校验')
    with TemporaryDirectory(prefix='hexu-delivery-') as tmp:
        folder = Path(tmp)
        with patch.dict(os.environ, dict(ERP_LOCAL_CONTEXT='sample', ERP_DEMO='0',
                    ERP_DB=str(folder/'local.sqlite3'), ERP_SECURE_COOKIE='0', ERP_FINANCE_FILES_MIB='2',
                    ERP_ADMIN_USER='localfinance', ERP_ADMIN_PASSWORD=secrets.token_urlsafe(24),
                    ERP_AGENT_FILE=str(folder/'ads.json'), ERP_REBATE_AGENT_ID='90',
                    ERP_JKY_INVENTORY_FILE=str(folder/'stock.json'),
                    ERP_JKY_ORDERS_FILE=str(folder/'sales.sqlite')), clear=True):
            exercise(folder, node)


if __name__ == '__main__':
    main()
