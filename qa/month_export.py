"""Read only the business columns of the merged Jackyun workbook.
Compare the orders by both IDs. Missing order dates are never replaced by payment dates.
"""
import collections
from contextlib import closing
from datetime import datetime, timedelta
from decimal import Decimal
import json
from pathlib import Path
import sqlite3
import sys
import xml.etree.ElementTree as E
from zipfile import ZipFile
import os
from unittest.mock import patch

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from qa import jky_month as month
from jky_local_catalog import ROOT
import order_snapshot as snap
from sales_amounts import _parse_cents

FIELDS=('订单编号','订单状态','销售渠道','发货仓库','物流公司','物流单号','网店订单号','发货时间','应收合计','货品编号','货品名称','规格','数量','单价','金额','赠品')
ADDITIONAL=('下单时间','揽收时间','签收时间','发货单状态','审核时间','审核状态','物流状态')
STATUS={v.replace('-',''):k for k,v in snap.STATUS_NAMES.items()}


def read(file,*,optional=()):
    fields=FIELDS+ADDITIONAL+tuple(optional)
    with ZipFile(file) as z, z.open('xl/worksheets/sheet1.xml') as stream:
        selected=None
        for _,row in E.iterparse(stream):
            if not row.tag.endswith('}row'): continue
            if selected is None:
                selected={c.get('r','').rstrip('0123456789'):''.join(c.itertext()).strip() for c in row
                          if ''.join(c.itertext()).strip() in fields}
                if not set(FIELDS)<=set(selected.values()) or len(selected)!=len(set(selected.values())):
                    raise ValueError('请使用销售单合并货品导出')
            else:
                values=dict.fromkeys(fields,'')
                for cell in row:
                    col=cell.get('r','').rstrip('0123456789')
                    if col in selected:
                        if cell.get('t')=='s' or any(e.tag.endswith('}f') for e in cell): raise ValueError('需使用原始导出')
                        values[selected[col]]=''.join(cell.itertext()).strip()
                yield values
            row.clear()


def serial(text):
    if not text:return ''
    if '-' in text:return month.stamp(text)
    return month.stamp(str(datetime(1899,12,30)+timedelta(seconds=round(Decimal(text)*86400))))


def row_key(r):
    return (r['order_no'],r['sku'],r['goods_name'],r['qty'],r['sale_cents'])


def known(folder):
    sources,shipping={},{}
    for f in ['orders.sqlite3','orders-recent.sqlite3','orders-month.sqlite3']:
        file=folder/f
        if not file.exists():continue
        with closing(sqlite3.connect(file.absolute().as_uri()+'?mode=ro',uri=True)) as db:
            db.row_factory=sqlite3.Row
            meta=db.execute('SELECT format FROM snapshot').fetchone()
            for row in db.execute('SELECT '+snap.line_columns(meta[0])+' FROM lines'):
                sources[row['line_id']]=dict(row)
    for f in (folder/'month-progress').glob('????-??-??-1.json'):
        part=json.loads(f.read_text())
        for info in part['deliveries']:
            shipping[info['order_no']]=info
        for row in part['rows']:
            sources[row['line_id']]=row
    index=collections.defaultdict(list)
    for r in sources.values(): index[row_key(r)].append(r)
    return index,shipping


def parse(file,start,end,folder,*,strict=False,quarantine=None):
    reference,shipping=known(folder)
    orders,rows,seen={},[],collections.Counter()
    excluded=set()
    if quarantine is not None:
        for v in read(file):
            qty=Decimal(v['数量'])
            if qty<=0 or qty!=int(qty):excluded.add(snap._text(v['订单编号']))
    for v in read(file):
        no=snap._text(v['订单编号'])
        web=snap._single_number(v['网店订单号'])
        status=STATUS[v['订单状态'].replace('-','')]
        sku=snap._label(v['货品编号'])
        name=snap._label(v['货品名称'])
        qty=Decimal(v['数量'])
        if no in excluded:
            stamp=serial(v['下单时间'])
            if not stamp or not start<=stamp<=end:raise ValueError('异常单时间无效')
            quarantine.append(dict(order_no=no,web_order_no=web,ordered_at=stamp,status=v['订单状态'],
                sku=sku,goods_name=name,qty=str(qty),amount=v['金额'],due=v['应收合计']))
            continue
        if qty<=0 or qty!=int(qty): raise ValueError('件数异常')
        ordered=serial(v['下单时间'])
        if strict and not ordered:raise ValueError('导出时请勾选下单时间')
        if v['下单时间'] and not (ordered and start<=ordered<=end):
            raise ValueError('下单时间超出所选范围')
        record=dict(order_no=no,status=status,status_name=v['订单状态'],sku=sku,goods_name=name,
            web_order_no=web,spec=snap._label(v['规格']),qty=int(qty),ordered_at=ordered,warehouse_name=snap._label(v['发货仓库']),
            source_shop_key=snap.source_key('jackyun.sale.export','channel',v['销售渠道']) if v['销售渠道'] else '',
            sale_cents=_parse_cents(v['金额']),amount_cents=None,allocated_cents=None,
            source_sale_unit_cents=_parse_cents(v['单价']),gift={'是':1,'否':0}.get(v['赠品']))
        info=dict(order_no=no,carrier=snap._label(v['物流公司']),tracking_no=snap._label(v['物流单号']),
            shipped_at=serial(v['发货时间']),signed_at=serial(v['签收时间']),picked_at=serial(v['揽收时间']),
            audited_at=serial(v['审核时间']),stockout_no='',source_audit=snap._label(v['审核状态']),
            source_logistics=snap._label(v['物流状态']),source_dispatch=snap._label(v['发货单状态']),
            company='',due_cents=_parse_cents(v['应收合计']))
        if orders.setdefault(no,info)!=info: raise ValueError('同一订单重复表头不一致')
        rows.append(record)
        seen[row_key(record)]+=1
    seq=collections.Counter()
    for r in rows:
        key=row_key(r)
        prior=reference.get(key,[])
        if len(prior)==seen[key]==1 and (not prior[0]['web_order_no'] or prior[0]['web_order_no']==r['web_order_no']):
            old=prior[0]
            if start<=old['ordered_at']<=end and (not r['ordered_at'] or old['ordered_at']==r['ordered_at']):
                r['ordered_at']=old['ordered_at']
                r['line_id']=old['line_id']
                for field in ('barcode','source_client','source_platform','source_brand','source_salesperson','web_sub_order_no'):
                    r[field]=old.get(field,'')
        if not r.get('line_id'):
            identity=json.dumps([key,r['web_order_no'],r['spec'],r['gift']])
            seq[identity]+=1
            r['line_id']=snap.source_key('jackyun.sale.export',identity,str(seq[identity]))
    grouped=collections.defaultdict(list)
    for r in rows: grouped[r['order_no']].append(r)
    for group in grouped.values():
        dates={r['ordered_at'] for r in group if r['ordered_at']}
        if len(dates)>1:raise ValueError('同单日期冲突')
        for r in group: r['ordered_at']=next(iter(dates),'')
        info=orders[group[0]['order_no']]
        api=shipping.get(info['order_no'])
        if api and dates and api['tracking_no'] and api['tracking_no']==info['tracking_no'] and api['shipped_at']==info['shipped_at']:
            for field in ('signed_at','picked_at','stockout_no','audited_at','company'):
                if not info[field]: info[field]=api[field]
    return dict(count=len(orders),deliveries=list(orders.values()),rows=rows,excluded=0)


def compare(folder,part):
    path=folder/month.NAME
    if not path.exists():return
    with closing(sqlite3.connect(path.absolute().as_uri()+'?mode=ro',uri=True)) as db:
        api={(n,w) for n,w in db.execute('SELECT DISTINCT order_no, web_order_no FROM lines')}
        book={(r['order_no'],r['web_order_no']) for r in part['rows']}
        print('订单号对比',len(book&api),'对一致，网页独有',len(book-api),'接口独有',len(api-book))
        print('吉客云订单号一致',len({n for n,_ in api}&{n for n,_ in book}))


if __name__=='__main__':
    file=Path(sys.argv[1])
    cutoff=datetime.fromtimestamp(file.stat().st_mtime,tz=snap.BJ).replace(tzinfo=None,microsecond=0)
    start=str(datetime.strptime(sys.argv[2],'%Y-%m-%d'))
    end=str(cutoff)
    month.month_window(start,end,str(snap._now()))
    part=parse(file,start,end,ROOT)
    print('网页导出',part['count'],'单',len(part['rows']),'行，含双号',len({r['order_no'] for r in part['rows'] if r['web_order_no']}),'单，缺下单时间',len({r['order_no'] for r in part['rows'] if not r['ordered_at']}),'单')
    print('物流单号',sum(bool(d['tracking_no']) for d in part['deliveries']),'发货时间',sum(bool(d['shipped_at']) for d in part['deliveries']))
    compare(ROOT,part)
    if len(sys.argv)>3 and sys.argv[3]=='--publish':
        with patch.object(snap,'LOCAL_EXPORT_END',end):
            print(month.publish(ROOT/'orders-export.sqlite3',start,end,[part]))
