"""Local finance workstation only. Read the ERP's published Jackyun snapshots via its CLI."""
import argparse
import json
import os
from pathlib import Path
import tempfile
import time

from concurrent.futures import ThreadPoolExecutor
from erp_cli import Client, ClientError


class SnapshotChanged(ValueError):
    pass


import full_runtime
ROOT = full_runtime.folder() if full_runtime.enabled() else Path(__file__).resolve().parent / 'data' / 'jky-private'
STOCK = 'ownerId skuId skuBarcode goodsNo goodsName skuName unitName displayUnit displaySpec'.split()
SALES = 'sku goods_name spec barcode qty sale_cents source_sale_unit_cents gift status'.split()


def pick(row, fields):
    return {k:row[k] for k in fields if k in row}


def get_pages(client, retail=False):
    path, query = ('/api/sales-desk', {'view':'retail'}) if retail else ('/api/trade/orders',{'source':'jackyun'})
    seen, rows, stamp = set(), [], None
    def read(offset):
        return client.request(path, query=dict(query, offset=offset))
    first=read(0)
    if (type(first.get("total")) is not int or not 0<=first['total']<=100000 or
            type(first.get("limit")) is not int or not 1<=first['limit']<=200):
        raise ValueError("快照不可用")
    def pages():
        yield first
        with ThreadPoolExecutor(max_workers=3) as pool:
            for start in range(first['limit'],first['total'],first['limit']*3):
                offsets=range(start,min(first['total'],start+first['limit']*3),first['limit'])
                yield from pool.map(read,offsets)
                time.sleep(.4)
    for resp in pages():
        if retail:
            meta = (resp['source'].get('end'),resp.get('revision'),resp.get('upstream',{}).get('observed_at'),resp['total'])
            if resp['source']['state'] not in ('ready','stale'):
                raise ValueError('库存不可读')
        else:
            meta = (resp.get('end'),resp.get('observed_at'),resp.get('start'),resp.get('total'))
            if resp.get('state') not in ('ready','stale'):
                raise ValueError('订单不可读')
        if stamp is not None and stamp!=meta:
            raise SnapshotChanged('翻页时快照更新')
        if not rows or len(rows)%(10*resp['limit'])==0:
            print('价格' if retail else '商品行',len(rows),'/',resp['total'],meta[0],flush=True)
        stamp = stamp or meta
        if (stamp != meta or not meta[0] or resp.get('offset') != len(rows) or type(resp.get('total')) is not int
                or not 0<=resp['total']<=100000 or not 1<=resp['limit']<=200
                or len(resp['rows']) != min(resp['limit'],resp['total']-len(rows))):
            raise ValueError('分页数据变化或不完整，本次未发布')
        for r in resp['rows']:
            if retail:
                d = r['detail']
                key = d['ownerId'], d['skuId']
                item = dict(pick(d,STOCK), price1_cents=r.get('remote_price'),
                            issue=r.get('issue') or r.get('remote_issue') or '')
            else:
                key = r['line_id']
                item = pick(r,SALES)
                item['day'] = r['ordered_at'][:10]
            if not key or key in seen:
                raise ValueError('同页或跨页重复')
            seen.add(key)
            rows.append(item)
        if len(rows)==resp['total']:
            return dict(end=meta[0],rows=rows,**(dict(reference=pick(resp.get('upstream',{}),('state','observed_at')))
                        if retail else dict(start=resp['start'],observed_at=resp['observed_at'])))
    raise ValueError('快照未读完')


def store(folder, name, data):
    folder.mkdir(mode=0o700,parents=True,exist_ok=True)
    if folder.is_symlink() or folder.stat().st_mode & 0o077:
        raise ValueError('请使用私有目录')
    with tempfile.NamedTemporaryFile('w',encoding='utf8',dir=folder,delete=False) as tmp:
        json.dump(data,tmp,ensure_ascii=False,separators=(',',':'))
    os.replace(tmp.name,folder/name)


def main():
    parser=argparse.ArgumentParser(description='下载商品、参考零售价和订单商品行，不写回，不保存账号、客户和收货人。')
    parser.add_argument('--url',required=True)
    parser.add_argument('--user',required=True)
    parser.add_argument('--only',choices=['stock','prices','sales'])
    args=parser.parse_args()
    client=Client(args.url)
    os.umask(0o077)
    saved=[]
    with client.session(args.user):
        for kind in ('stock','prices','sales'):
            if args.only and args.only!=kind:
                continue
            try:
                if kind=='stock':
                    obj=client.request('/api/trade/stock',query={'include_jackyun':'1'})['jackyun']
                    if obj['kind']!='inventory' or not obj['rows']:
                        raise ValueError('无库存')
                    fields=STOCK+'warehouseId warehouseName currentQuantity useQuantity lockedQuantity'.split()
                    data=dict(end=obj['end'],rows=[pick(r,fields) for r in obj['rows']])
                else:
                    for attempt in range(3):
                        try:
                            data=get_pages(client,retail=kind=='prices')
                            break
                        except SnapshotChanged:
                            if attempt==2:
                                raise
                            print('同步刚刚切换快照，从首页重新核对',flush=True)
                            time.sleep(1)
                store(ROOT,kind+'.json',data)
                saved.append(kind)
                print(kind, data['end'],len(data['rows']),{k:sum(r.get(k) not in (None,'') for r in data['rows'])
                      for k in ('goodsName','goodsNo','skuBarcode','price1_cents','sale_cents','source_sale_unit_cents','sku')
                      if any(k in r for r in data['rows'])},data.get('reference',''),flush=True)
            except (ClientError,KeyError,ValueError,OSError) as exc:
                print(kind,'未更新',type(exc).__name__,str(exc)[:75] if isinstance(exc,(ClientError,KeyError,ValueError)) else '',flush=True)
    if len(saved)!=(1 if args.only else 3):
        raise SystemExit(1)


if __name__=='__main__':
    main()
