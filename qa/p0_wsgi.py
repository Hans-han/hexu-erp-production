"""Local test transport for the compiled employee UI. Runs a temporary --p0 ledger only."""
import contextlib
import io
import json
import os
from pathlib import Path
import sys
from wsgiref.util import setup_testing_defaults
from unittest.mock import patch

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
from qa import full_erp


class TestClient:
    def __init__(self):
        self.cookie=''
        self.token=''
        self.preview_archive=None

    def request(self,path,method='GET',body='',headers=None):
        import server
        if not path.startswith(('/api/', '/static/')) and path!='/':
            raise ValueError('unexpected path')
        env={}
        setup_testing_defaults(env)
        addr='127.0.0.1:10180'
        raw=body.encode()
        env.update(HTTP_HOST=addr,SERVER_NAME='127.0.0.1',SERVER_PORT='10180',REMOTE_ADDR='127.0.0.1',
                   REQUEST_METHOD=method,PATH_INFO=path.partition('?')[0],QUERY_STRING=path.partition('?')[2],
                   CONTENT_LENGTH=str(len(raw)),HTTP_COOKIE=self.cookie,HTTP_ORIGIN='http://'+addr)
        for key,value in (headers or {}).items():
            name=key.upper().replace('-','_')
            if name=='CONTENT_TYPE':
                env[name]=value
            elif name in ('ACCEPT','X_CSRF_TOKEN'):
                env['HTTP_'+name]=value
        env['wsgi.input']=io.BytesIO(raw)
        res={}
        app=server.application
        if self.preview_archive is not None:
            from local_archive.gateway import mount
            app=mount(app,self.preview_archive,trial=True)
        reply=app(env,lambda status,h:res.update(status=int(status.split()[0]),headers=dict(h)))
        try:
            res['body']=b''.join(reply).decode()
        finally:
            if hasattr(reply,'close'):
                reply.close()
        h=res.pop('headers')
        if h.get('Set-Cookie'):
            self.cookie=h['Set-Cookie'].split(';')[0]
        res['type']=h['Content-Type']
        return res

    def call(self,path,payload=None,expected=200):
        res=self.request(path,'GET' if payload is None else 'POST',
                         '' if payload is None else json.dumps(payload),
                         {'Content-Type':'application/json','X-CSRF-Token':self.token})
        if res['status']!=expected:
            raise ValueError((path,res['status'],res['body'][:160]))
        data=json.loads(res['body'])
        if isinstance(data,dict) and data.get('csrf'):
            self.token=data['csrf']
        return data

    def login(self):
        res=self.call('/api/login',dict(username='localfinance',password=os.environ['ERP_ADMIN_PASSWORD']))
        if res.get('local_context')!='sample' or not res.get('trial_sheets'):
            raise RuntimeError('expected the isolated sample ledger')


def tax_request(client, path, row, version):
    """Reapply one sample order with a separate, fictitious enterprise tax ID."""
    key = row['line_id']
    tax = 'TEST00000000000003'
    returned = client.call(path, dict(action='invoice_return', version=version,
        entries=[dict(line_id=key, reason='演练税局模板，更换模拟企业抬头')]))
    client.call(path, dict(action='title', version=returned['version'], line_id=key,
        title='青禾优选（税局导出演练）有限公司', tax=tax))
    detail = client.call(path+'?view=line&line_id='+key)
    title_id = next(t['id'] for t in detail['titles'] if t['tax']==tax)
    request = client.call(path, dict(action='invoice_request', version=detail['version'],
        entries=[dict(line_id=key, title_id=title_id, kind='专票', note='本机演练，禁止提交税局')]))
    return title_id, request['version']


def confirm_tax_sample(client, path):
    scope = '&start=2000-01-01&end=2099-12-31'
    report = client.call(path+'?view=report'+scope)
    group = next(g for g in report['invoice_groups'] if g['side']=='in' and g['number']=='SIM-IN-003')
    client.call(path, dict(action='invoice_total', version=report['version'], confirmed=True,
        side='in', number=group['number'], amount=4800, fingerprint=group['fingerprint']))
    check = client.call(path+'?view=invoice_preflight'+scope)
    if (check['count'], check['total_cents'], check['unchecked']) != (1, 7800, 0):
        raise RuntimeError('模拟税局导出数据未通过预检')


def add_tax_batch(client, path):
    """Extend the isolated P0 fixture with seven freshly reviewed orders."""
    import order_snapshot
    if os.environ.get('ERP_LOCAL_CONTEXT') != 'sample':
        raise RuntimeError('多单演练仅限本机模拟账套')
    snapshot = os.environ['ERP_JKY_ORDERS_FILE']
    page = order_snapshot.page(snapshot)
    items = {r['sku']: r for r in page['rows']}
    if page['total'] != 7 or {r['order_no'] for r in page['rows']} != {f'SIM-{i:04}' for i in range(1, 8)}:
        raise RuntimeError('本机订单演练数据不符')
    # Repeated SKUs span customers. The two serums have different package sizes.
    batch = [
        ('澄光生活', '普票', 'SKN-001', 12, 1850, 1000),
        ('澄光生活', '普票', 'CH-030', 6, 6800, 3900),
        ('澄光生活', '普票', 'AA-120', 10, 2600, 1600),
        ('澄光生活', '普票', 'BT-500', 4, 4250, 2500),
        ('南木商贸', '专票', 'CH-050', 8, 9800, 5700),
        ('南木商贸', '专票', 'SKN-001', 20, 1850, 1000),
        ('南木商贸', '专票', 'BT-500', 6, 4250, 2500),
    ]
    new = []
    for i, (_, _, sku, qty, price, _) in enumerate(batch, 8):
        amount = qty * price
        goods = items[sku]['goods_name'] + {'CH-030': ' 30ml', 'CH-050': ' 50ml'}.get(sku, '')
        new.append(dict(items[sku], line_id=f'JKY-{i:064x}', order_no=f'SIM-{i:04}', goods_name=goods,
                        qty=qty, sale_cents=amount, amount_cents=amount, allocated_cents=amount))
    order_snapshot.publish(snapshot, dict(start=page['start'], end=page['end'], observed_at=page['observed_at'],
                                          rows=page['rows'] + new))
    titles, requests, approvals = {}, [], []
    for row, (buyer, kind, sku, qty, price, cost) in zip(new, batch):
        key = row['line_id']
        detail = client.call(path+'?view=line&line_id='+key)
        result = client.call(path, dict(action='line', version=detail['version'], line_id=key, client=buyer,
            brand='素植研社', sku=sku, platform='店铺直销', sale=price, supply=cost, freight=310,
            packing=50, other=0, signature=detail['live']['signature']))
        if buyer not in titles:
            tax = 'TEST' + row['order_no'][-4:].zfill(14)
            result = client.call(path, dict(action='title', version=result['version'], line_id=key,
                title=buyer+'（模拟）有限公司', tax=tax))
            detail = client.call(path+'?view=line&line_id='+key)
            titles[buyer] = next(t['id'] for t in detail['titles'] if t['tax'] == tax)
        requests.append(dict(line_id=key, title_id=titles[buyer], kind=kind, note='本机演练，禁止提交税局'))
        approvals.append(dict(line_id=key, title_id=titles[buyer], in_no='SIM-IN-BATCH',
                              incoming=row['goods_name'], in_qty=qty, in_amount=qty * cost))
    request = client.call(path, dict(action='invoice_request', version=result['version'], entries=requests))
    client.call(path, dict(action='invoice_batch', version=request['version'], entries=approvals))
    scope = '&start=2000-01-01&end=2099-12-31'
    report = client.call(path+'?view=report'+scope)
    group = next(g for g in report['invoice_groups'] if g['side']=='in' and g['number']=='SIM-IN-BATCH')
    client.call(path, dict(action='invoice_total', version=report['version'], confirmed=True,
        side='in', number=group['number'], amount=sum(r['in_amount'] for r in approvals), fingerprint=group['fingerprint']))
    check = client.call(path+'?view=invoice_preflight'+scope)
    expected = (len(new)+1, 7800+sum(r['sale_cents'] for r in new), 0)
    if (check['count'], check['total_cents'], check['unchecked']) != expected:
        raise RuntimeError('多单演练未通过导出预检')
    print(f"批量导出演练已就绪，待开票 {check['count']} 行，价税合计 ¥{check['total_cents']/100:,.2f}。")


def prepare_session(tax=False, tax_batch=False):
    tax = tax or tax_batch
    client=TestClient()
    client.login()
    # Put a verified individual balance on the lowest-spend sample account.
    import ad_monitor
    now = ad_monitor._now()
    client.call('/api/ad-monitor', dict(action='balance', day=now.date().isoformat(),
        time=now.strftime('%H:%M'), account_id='190000000000987652', company_id='36',
        reference='演练余额凭据', balance='200000', version=0))
    # Stage one reviewed line in this disposable fixture for the pool preflight.
    path = '/api/sales-desk'
    pool = client.call(path+'?view=invoice_pool&start=2000-01-01&end=2099-12-31&status=pending')
    row = next(x['source'] for x in pool['rows'] if x['source']['order_no']=='SIM-0003')
    title_id, version = 1, pool['version']
    if tax:
        title_id, version = tax_request(client, path, row, version)
    client.call(path, dict(action='invoice_batch', version=version, entries=[
        dict(line_id=row['line_id'], title_id=title_id, in_no='SIM-IN-003',
             incoming=row['goods_name'], in_qty=3, in_amount=4800)]))
    if tax:
        confirm_tax_sample(client, path)
    if tax_batch:
        add_tax_batch(client, path)
    return client


def ui_session(shared=False, tax=False, tax_batch=False, materials=False, sales=False, volume=False):
    client=prepare_session(tax, tax_batch or sales)
    if sales:
        from qa.sales_sample import add_yesterday
        add_yesterday(client)
        if volume:
            from qa.sales_sample import add_volume
            add_volume(client)
    if shared:
        # Only this disposable, isolated ledger gets a synthetic shared viewer.
        import secrets
        import server
        password = secrets.token_urlsafe(24)
        with contextlib.closing(server.connect()) as db:
            server.maintain_user(db,'preview',password,'viewer')
        client = TestClient()
        current = client.call('/api/login',dict(username='preview',password=password))
        if current['role']!='admin' or not current.get('unified_admin'):
            raise RuntimeError('shared trial account did not inherit administrator access')
    if materials:
        # Disposable demo must never mount the user's private archive.
        client.preview_archive=Path(os.environ['ERP_DB']).parent/'archive-demo'
    for req in sys.stdin:
        print(json.dumps(client.request(**json.loads(req))),file=sys.__stdout__,flush=True)


if __name__=='__main__':
    preview = '--preview' in sys.argv
    tax = '--tax' in sys.argv
    tax_batch = '--tax-batch' in sys.argv
    materials = '--archive-demo' in sys.argv
    volume = '--volume' in sys.argv
    sales = '--sales' in sys.argv or volume
    snapshots = contextlib.nullcontext()
    if sales:
        from qa.sales_sample import sales_snapshots
        snapshots = sales_snapshots()
    with snapshots,contextlib.redirect_stdout(sys.stderr),patch.object(sys,'argv',['full_erp.py','--p0','--check']):
        full_erp.main(probe=lambda:ui_session(preview, tax, tax_batch, materials, sales, volume))
