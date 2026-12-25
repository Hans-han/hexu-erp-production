"""Select up to five complete, non-gift orders from interior rows of ERP snapshot pages.
Only stores business keys and item amounts on the private local workstation.
"""
from collections import defaultdict
from pathlib import Path
import sys
import argparse
import os

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from jky_local_catalog import ROOT, store, Client, pick


def select(samples):
    groups = defaultdict(list)
    meta = None
    seen = set()
    for page in samples:
        stamp = (page['observed_at'], page['end'], page['start'], page['total'])
        if page['state'] not in ('ready', 'stale') or (meta and meta != stamp):
            raise ValueError('销售快照已变更')
        meta = stamp
        rows = page['rows']
        if len(rows) < 3:
            continue
        edge = {r['order_no'] for r in (rows[0], rows[-1])}
        for row in rows:
            if row['order_no'] in edge:
                continue
            if row['line_id'] in seen:
                raise ValueError('订单行重复')
            seen.add(row['line_id'])
            groups[row['order_no']].append(pick(row, (
                'line_id', 'order_no', 'web_order_no', 'sku', 'goods_name', 'barcode', 'spec',
                'ordered_at', 'status', 'qty', 'sale_cents', 'source_sale_unit_cents', 'gift')))
    selected, used = [], set()
    for status, kind in [('9090','multi'), ('9090','lines'), ('9090','single'),
                         ('6000','multi'), ('6000','single'), ('9090','single'), ('6000','single'),
                         ('9090','single'), ('6000','single')]:
        candidates = []
        for k,g in groups.items():
            if (k in selected or len(g)>3 or
                not all(r['status']==status and r['gift']!=1 and r.get('sale_cents') and r['sku'] for r in g)):
                continue
            if kind=='multi' and not any(r['qty']>1 for r in g): continue
            if kind=='lines' and len(g)<2: continue
            if kind=='single' and (len(g)>1 or g[0]['qty']!=1): continue
            candidates.append(k)
        if candidates:
            key=min(candidates, key=lambda k: (len(used.intersection(r['sku'] for r in groups[k])),len(groups[k])))
            used.update(r['sku'] for r in groups[key])
            selected.append(key)
        if len(selected)==5:
            break
    if not selected:
        raise ValueError('当前分页未找到发货或完成订单')
    return dict(time=meta[0], end=meta[1], rows=[r for k in selected for r in groups[k]])


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--url',required=True)
    parser.add_argument('--user',required=True)
    args=parser.parse_args()
    client=Client(args.url)
    os.umask(0o077)
    with client.session(args.user):
        def page(skip):
            return client.request('/api/trade/orders',query={'source':'jackyun','offset':skip})
        first=page(0)
        last=(first['total']-1)//first['limit']
        offsets=sorted({round(last*f)*first['limit'] for f in (.68,.91,.98)})
        report=select([first]+[page(n) for n in offsets if n])
        confirmed=[]
        for k in dict.fromkeys(r['order_no'] for r in report['rows']):
            p=client.request('/api/trade/orders',query={'source':'jackyun','q':k,'offset':0})
            if p['observed_at']!=report['time'] or p['total']!=len(p['rows']):
                raise ValueError('核对订单时快照切换或结果未读全')
            confirmed.extend(r['line_id'] for r in p['rows'] if r['order_no']==k)
        if sorted(confirmed)!=sorted(r['line_id'] for r in report['rows']):
            raise ValueError('明细清单变化或不完整')
    store(ROOT,'order_sample.json',report)
    print(report['time'],len(set(r['order_no'] for r in report['rows'])),'单',
          len(confirmed),'行', [(r['status'],r['qty'],bool(r.get('web_order_no'))) for r in report['rows']])


if __name__=='__main__':
    main()
