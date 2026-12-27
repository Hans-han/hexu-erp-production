"""Local acceptance only: explain both price checks for corroborated order lines.

All *_cents amounts are integer CNY cents per item. A current supplier catalogue
reference is intentionally separate from an audited purchase and never fills it.
Neither a resale amount nor a receipt remainder can prove a price agreement.
"""
from collections import Counter, defaultdict
from decimal import Decimal
import os
from pathlib import Path

import sales_pricing
from qa import (customer_price_book as book, distribution_sources as distribution,
                paired_documents, pending_receipts as receipts,
                real_finance_evidence as ev, supplier_catalog)


def _customer(row, party, verified, refs, clients, skus):
    code=party.get('client_code')
    if not book._id(code):
        return dict(customer_reason='缺客户编号，店铺名不能确定结算客户')
    if code not in clients:
        return dict(customer_reason=('该编号无报价，同货号仅见其他客户报价' if row['sku'] in skus
                                     else '该编号及货号均无报价'))
    key=(code,row['sku'])
    if not any(key in source for source in (refs.quotes,refs.api,refs.archive)):
        return dict(customer_reason='有客户报价，但未覆盖该货号')
    # Use the entire period's conflict checks. A single line in the subset
    # cannot establish that no alternative prices were present on that day.
    item=verified.get(row['line_id'])
    if (not item or item['client']!=code or item['channel']!=party.get('channel')
            or not item['quote'] or ev._quote(item,refs,refs.archive)!=item['quote'][0]):
        return dict(customer_reason='有同款报价，渠道、有效期、规格或价格需复核')
    return dict(customer_reason='有效报价与原单单价一致',customer_cents=item['sale'])


def _catalog(folder):
    file=folder/supplier_catalog.FILE
    index=defaultdict(list)
    if not os.path.lexists(file):
        return index,None
    doc=ev._json(file)
    for item in supplier_catalog._validate(doc):
        if (item['type']=='普通' and item['active']=='是' and item['currency']=='人民币'
                and all(book._id(item[k]) for k in supplier_catalog.IDENTITY)):
            price=Decimal(item['reference'])*100
            if price>0:
                index[tuple(item[k] for k in supplier_catalog.IDENTITY)].append(price)
    return index,doc['loaded_at']


def _sheets(folder,rows,refs):
    """Add exact supplier and settlement company to the product match."""
    covered=set()
    index=defaultdict(list)
    # Validates the entire source, document IDs, audit dates, units and totals.
    ev._supplier_stats(folder,rows,refs,covered=covered)
    if not covered:
        return covered,index
    doc=ev._json(folder/ev.SUPPLIER)
    cancelled={q['报价单号'] for q in doc['excluded']}
    for q in doc['sheets']:
        if (q['报价单号'] in cancelled or q['状态']!='已审核' or
                q['报价类型']!='货品报价' or q['币种']!='人民币'):
            continue
        party=receipts._hash(q['供应商'],q['结算公司'])
        for item in q['明细']:
            key=tuple(item[k] for k in ('货品编号','货品名称','规格','条码','单位'))
            index[key,party].append((q,Decimal(item['供应商报价(含税)'])*100))
    return covered,index


def _supplier(row,party,receipt,catalog,sheets,link):
    result=dict(supplier_sheet=False,supplier_match=None)
    if link:
        result.update(supplier_reason='已核对采购单明细与含税单价',
                      supplier_cents=ev.calibration._cost(link['unit_price']))
    key=(row['sku'],row['goods_name'],row['spec'],party.get('barcode'),party.get('unit'))
    if (row['gift']!=0 or row.get('combo_role') or row.get('combo_sku')
            or row.get('goods_type','').startswith('组合装') or not all(map(book._id,key))
            or row['barcode'] and row['barcode']!=key[3] or row['unit'] and row['unit']!=key[4]):
        result.setdefault('supplier_reason','请核对采购行、商品规格及计量单位')
        return result
    prices,observed=catalog
    options=prices.get(key,())
    if len(options)!=1 or options[0]!=int(options[0]):
        result.setdefault('supplier_reason','缺唯一可按分核对的供应商价目及已核采购行')
        return result
    price=int(options[0])
    result.update(supplier_reference_cents=price,supplier_catalog_at=observed)
    if not receipt or receipt['qty']!=row['qty'] or receipt['settled'] or not receipt['unchanged']:
        result.setdefault('supplier_reason','有商品参考价，须核实采购行与剩余结算数量')
        return result
    result['supplier_match']=price*row['qty']==receipt['paired_cents']
    covered,index=sheets
    candidates=[(sheet,cents) for sheet,cents in index.get((key,receipt['party_hash']),())
                if max(sheet['审核时间'],sheet['有效起始时间'])<=row['ordered_at']
                and (not sheet['有效截止时间'] or row['ordered_at']<sheet['有效截止时间'])]
    if row['line_id'] in covered and len(candidates)==1 and candidates[0][1]==price:
        result['supplier_sheet']=True
    if not result['supplier_match']:
        reason='价目乘数量与入库剩余金额不符，需核对采购行'
    elif result['supplier_sheet']:
        sheet=candidates[0][0]
        reason=('同供应商报价未填有效期，缺已核采购行' if not sheet['有效起始时间'] and not sheet['有效截止时间']
                else '同供应商报价相符，缺已核采购行')
    else:
        reason='仅商品价目相符，缺同主体同价报价及已核采购行'
    result.setdefault('supplier_reason',reason)
    return result


def _signature(path):
    extra=(distribution.FILE,distribution.PARTIES,paired_documents.FILE)
    return ev._bound(path),tuple(ev.local_wms._private_file(path.with_name(k))
                                for k in extra if os.path.lexists(path.with_name(k)))


def inspect_prices(path,rows):
    """Return one admin-only diagnostic per line; no writes, raw party data or credentials."""
    path=Path(path).absolute()
    signature=_signature(path)
    parties,_=distribution._index(path)
    start,end,coverage,_,original,_=ev._order_window(path)
    ev.require(all(k in parties and original.get(k)==r and k==r['line_id'] for k,r in rows.items()),
               'sales scope mismatch')
    stamp=book._signature(path)
    refs=book._refs(stamp)
    keys=set(refs.quotes) | set(refs.api) | set(refs.archive)
    clients={client for client,_ in keys}
    skus={sku for client,sku in keys if book._id(client)}
    verified=book._inspect(stamp,start,end)[2]
    catalog=_catalog(path.parent)
    sheets=_sheets(path.parent,rows,refs)
    links=paired_documents.receipt_links(path,rows)
    audits=ev.auto_purchases.report_rows(path.parent,sample_time=coverage['observed_at'],snapshot_path=path)
    counts=Counter(tuple(r['purchase_link'][k] for k in ev.flow.PURCHASE)
                   for r in audits.values() if r.get('purchase_link'))
    result={}
    for k,row in rows.items():
        party=parties[k]
        customer=_customer(row,party,verified,refs,clients,skus)
        supplier=_supplier(row,party,links.get(k),catalog,sheets,ev._purchase(row,audits,counts))
        result[k]=dict(**customer,**supplier,product_warning=sales_pricing.source_issue(row))
    ev.require(signature==_signature(path) and stamp==book._signature(path),'price evidence changed')
    return result
