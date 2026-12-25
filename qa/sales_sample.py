"""Sales rehearsal records for the disposable --sales ledger only."""
from contextlib import contextmanager
from datetime import timedelta
import json
import os
from pathlib import Path
from unittest.mock import patch
from urllib.parse import urlencode


PRODUCTS = {
    'SKN-001': ('50g', '00000001'),
    'CH-030': ('30ml', '00000002'),
    'AA-120': ('120g', '00000003'),
    'BT-500': ('500ml', '00000004'),
    'CH-050': ('50ml', '00000005'),
}


def _check(path):
    folder = Path(os.environ['ERP_DB']).parent
    if (os.environ.get('ERP_LOCAL_CONTEXT') != 'sample' or
            not folder.name.startswith('hexu-local-erp-') or
            Path(path) != folder / 'sales.sqlite' or Path(path).is_symlink()):
        raise RuntimeError('销售演练仅限临时模拟账套')


def _decorate(row, buyer, brand, owner):
    spec, barcode = PRODUCTS[row['sku']]
    return dict(row, spec=spec, barcode=barcode, web_order_no='00310000000000'+row['order_no'][-4:],
                source_client=buyer, source_brand=brand, source_salesperson=owner,
                source_platform='店铺直销',source_sale_unit_cents=(
                    row['sale_cents']//row['qty'] if row['sale_cents'] is not None and
                    not row['sale_cents'] % row['qty'] else None))


@contextmanager
def sales_snapshots():
    """Set source identifiers before pricing, so even archived lines carry both numbers."""
    import order_snapshot
    publish = order_snapshot.publish

    def with_metadata(path, report, **kwargs):
        _check(path)
        rows = []
        for row in report['rows']:
            number = int(row['order_no'].removeprefix('SIM-'))
            if number <= 14:
                client = '青禾优选' if number <= 7 else '澄光生活' if number <= 11 else '南木商贸'
                owner = '演练销售' if number == 2 else ('林晓', '周晨')[number % 2]
                row = _decorate(row, client, '素植研社', owner)
            rows.append(row)
        publish(path, dict(report, rows=rows), **kwargs)

    with patch.object(order_snapshot, 'publish', with_metadata):
        yield


def _ad_samples(client):
    """Enrich only the disposable sales ledger. Exercise the real daily and material readers."""
    import ad_monitor
    import rebate_source

    _check(os.environ['ERP_JKY_ORDERS_FILE'])
    folder = Path(os.environ['ERP_DB']).parent
    path = Path(os.environ['ERP_AGENT_FILE'])
    if path != folder / 'ads.json' or path.is_symlink():
        raise RuntimeError('广告演练仅限临时模拟账套')
    feed = json.loads(path.read_text(encoding='utf-8'))
    if feed['agent_id'] != 90 or len(feed['days']) != 75:
        raise RuntimeError('广告演练缺少模拟日报')
    # Bind exactly one simulated advertiser to the matching sales client.
    # Keep the other two unlinked so the hold message can be rehearsed.
    import ads
    import server
    from contextlib import closing
    with closing(server.connect()) as db, db:
        ads.account(db, dict(account_id='190000000000987651', client='澄光生活',
                             wallet_id='SIM-WALLET-35', start_date=min(feed['days'])))
    materials = []
    for i, (day, rows) in enumerate(sorted(feed['days'].items())):
        for j, row in enumerate(rows):
            aid = row['advertiser_id']
            if aid != str(190000000000987650+j) or row['company_id'] != str(34+j):
                raise RuntimeError('广告演练账户不匹配')
            if j == 1:
                row.update(customer='澄光生活', advertiser_name='澄光生活 · 店铺推广')
            full = row['cost_cents']
            standard = full*(18+(i*3+j*7)%23)//100
            full_grant = full*(8+(i+j*5)%12)//100
            standard_grant = standard*(12+(i*5+j)%17)//100
            row.update(promotion_source='qianchuan_daily', promotion_day=day,
                       standard_cents=standard, standard_grant_cents=standard_grant,
                       standard_non_grant_cents=standard-standard_grant,
                       roi2_source='qianchuan_daily', roi2_day=day,
                       roi2_grant_cents=full_grant, roi2_non_grant_cents=full-full_grant)
            total = standard+full
            debut = total*(12+(i+3*j)%14)//100
            quality = total*(29+(i*4+j)%17)//100
            both = total*(4+(i+j)%6)//100
            portions = [(debut, True, False), (quality, False, True), (both, True, True),
                        (total-debut-quality-both, False, False)]
            for k, (amount, first, good) in enumerate(portions):
                materials.append(dict(account_id=aid, day=day, material_id=f'{j+1}{k+1}',
                                      cost_cents=amount, first=first, quality=good))
    # One combined campaign file. Dual-tagged rows contribute to both ratios
    # but appear only once in the amount reconciled against promotion spend.
    digest = rebate_source._hash
    encode = rebate_source._json
    body = dict(version=1, agent='90', reference='本机模拟推广明细', cfg_hash=digest('sales-sample-v1'),
                tasks={'sales-sample': dict(sha256=digest(encode(materials)), day=None)}, rows=materials)
    material_path = folder / 'promotion-materials.json'
    with material_path.open('x', encoding='utf-8') as output:
        output.write(encode(dict(body, integrity=digest(encode(body)))))
    path.write_text(encode(feed), encoding='utf-8')
    os.environ['ERP_QC_TOTAL_MATERIAL_FILE'] = str(material_path)
    now = ad_monitor._now()
    client.call('/api/ad-monitor', dict(action='balance', day=now.date().isoformat(),
        time=now.strftime('%H:%M'), account_id='190000000000987650', company_id='34',
        reference='模拟余额预警凭据', balance='0', version=0))
    report = client.call('/api/ad-monitor?kind=monitor&day='+now.date().isoformat())
    latest = [row['latest'] for row in report['rows']]
    if len(latest) != 3 or not all(
            item['promotion_cents'] == item['total_cents'] + item['standard_cents'] ==
            item['grant_cents'] + item['non_grant_cents'] + item['standard_grant_cents'] +
            item['standard_non_grant_cents'] and 0 < item['first_bps'] < item['quality_bps'] < 10000
            for item in latest):
        raise RuntimeError('广告演练拆分或素材占比核对失败')


def add_yesterday(client):
    import order_snapshot
    import trade
    snapshot = os.environ['ERP_JKY_ORDERS_FILE']
    _check(snapshot)
    page = order_snapshot.page(snapshot)
    if {r['order_no'] for r in page['rows']} != {f'SIM-{n:04}' for n in range(1,15)}:
        raise RuntimeError('请先完成模拟开票批次')
    yesterday = (trade.today() - timedelta(days=1)).isoformat()
    # One owner with two brands and one brand with two owners. Last row awaits pricing.
    plans = [
        ('青禾优选', '素植研社', '林晓', 'AA-120', 12, 2600, 1600),
        ('澄光生活', '澄光护理', '林晓', 'BT-500', 8, 4250, 2500),
        ('南木商贸', '素植研社', '周晨', 'CH-030', 10, 6800, 3900),
        ('青禾优选', '澄光护理', '周晨', 'CH-050', 5, 9800, None),
    ]
    goods = {r['sku']:r['goods_name'] for r in page['rows']}
    new = []
    for i, (buyer, brand, owner, sku, qty, price, _) in enumerate(plans, 15):
        amount = qty*price
        row = dict(line_id=f'JKY-{i:064x}', order_no=f'SIM-{i:04}', goods_name=goods[sku], sku=sku,
                   ordered_at=f'{yesterday} {i:02}:15:00', status='9090', gift=0,
                   qty=qty, sale_cents=amount, amount_cents=amount, allocated_cents=amount)
        new.append(_decorate(row, buyer, brand, owner))
    order_snapshot.publish(snapshot, dict(start=yesterday+' 00:00:00', end=page['end'],
                                         observed_at=page['observed_at'], rows=page['rows']+new))
    path = '/api/sales-desk'
    for row, (_, _, owner, sku, qty, price, cost) in zip(new, plans):
        if cost is None:
            continue
        key = row['line_id']
        detail = client.call(path+'?view=line&line_id='+key)
        result = client.call(path, dict(action='line', line_id=key, version=detail['version'],
            client=row['source_client'], brand=row['source_brand'], sku=sku, platform='店铺直销',
            sale=price, supply=cost, freight=310, packing=50, other=0, signature=detail['live']['signature']))
        result = client.call(path, dict(action='attribution', line_id=key, version=result['version'],
            owner=owner, spend=None, evidence=''))
        if row is new[0]:
            client.call(path, dict(action='receivable', line_id=key, version=result['version'],
                bill='SIM-AR-015', company='演练收款主体', issued=yesterday, days=1, confirmed=True,
                evidence='演练对账记录', amount=qty*price, received=0))
    # A complete price match and an unresolved supply price can be rehearsed side by side.
    version=client.call(path+'?view=rules')['version']
    version=client.call(path,dict(action='rule', client='青禾优选', sku='CH-030', supply=1600, sale=2600,
                                  note='模拟客户价目表', version=version))['version']
    client.call(path,dict(action='rule', client='青禾优选', sku='CH-050', supply=5600, sale=9800,
                          note='模拟客户价目表', version=version))
    perf = client.call(path+'?view=performance&period=yesterday')
    stats = perf['summary']
    if (stats['lines'], stats['unpriced'], stats['net'], len(perf['groups']), perf['window']['complete']) != (4,1,133200,4,True):
        raise RuntimeError('昨日业绩未通过演练自检')
    query = urlencode(dict(origin='销售对账', settlement='unpaid', client='青禾优选', brand='素植研社'))
    receivables = client.call('/api/collection-desk?'+query)
    if not any(r['bill']=='SIM-AR-015' and r['balance']==31200 and r['active'] for r in receivables['rows']):
        raise RuntimeError('未核销应收未通过演练自检')
    _ad_samples(client)
    print('销售演练就绪，昨日 3 行已核价，净额 ¥1,332，1 行待核价。未核销 SIM-AR-015，¥312。')


def add_volume(client):
    """Only for an explicit --volume run. The ordinary rehearsal stays small."""
    import order_snapshot
    path=os.environ['ERP_JKY_ORDERS_FILE']
    _check(path)
    page=order_snapshot.page(path)
    assert page['total']==18
    sample={r['order_no']:r for r in page['rows']}
    client_name='云杉商贸'
    rows=list(page['rows'])
    for i in range(3000):
        base=sample['SIM-0006' if i<2900 else 'SIM-0007']
        row=dict(base,order_no=f'SIM-{i+1001}',line_id=f'JKY-{i+1001:064x}',
                 web_order_no=f'00340000000000{i+1001}',source_client=client_name,
                 source_salesperson='周晨')
        rows.append(row)
    # One extra row specifically exercises the exception paths on both screens.
    rows.append(dict(sample['SIM-0018'],line_id=f'JKY-{5001:064x}',order_no='SIM-5001',
                     web_order_no='003400000000005001',barcode='00000002'))
    order_snapshot.publish(path,dict(start=page['start'],end=page['end'],
                                        observed_at=page['observed_at'],rows=rows))
    url='/api/sales-desk'
    client.call(url,dict(action='rule',client=client_name,sku='CH-030',supply=1600,sale=2600,
                         note='演练报价',version=client.call(url+'?view=rules')['version']))
    groups=client.call(url+'?'+urlencode(dict(view='price_groups', client=client_name)))
    if {g['supply']:len(g['orders']) for g in groups['groups']}!={1600:2900,None:100} or groups['blocked']:
        raise RuntimeError('跨页分组未对齐')
    print('云杉商贸 3000 行 · 2900 行已匹配 + 100 行缺供货价。另查 SIM-5001 查看条码冲突。')
