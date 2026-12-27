"""Optional read-only Jackyun sales export cross-check. Never proves payment, cost or an invoice.

Only an order digest, a full list of item digests and document field presence
are saved locally. No address, contact, note, order number or customer is kept.
"""
from collections import defaultdict
from hashlib import sha256
from io import BytesIO
import json
from pathlib import Path
import re
from xml.etree import ElementTree as XML
from zipfile import ZipFile

from jky_local_catalog import store
from qa import local_platform_after, pending_receipts as receipt, supplier_catalog

FILE='finance-sales-signals.json'
FORMAT='jackyun.sales-finance-signals.v1'
FIELDS='订单编号 网店订单号 订单状态 赠品 货品编号 货品名称 规格 数量 单价 金额 供应商结算金额 收款状态 收款金额 结算时间 发票号码'.split()
DIGEST=receipt.DIGEST
_hash=receipt._hash


def _check(ok):
    if not ok:
        raise ValueError('请使用吉客云原始销售单合并货品导出，含双单号和财务列')


def _rows(raw):
    with ZipFile(BytesIO(raw)) as z:
        names=z.namelist()
        sheet=supplier_catalog.SHEET
        _check(len(names)==len(set(names))<=64 and
               [n for n in names if n.startswith('xl/worksheets/')]==[sheet]
               and not any(n.endswith('.bin') or n.startswith('xl/externalLinks/') for n in names)
               and z.getinfo(sheet).file_size<receipt.MAX_XML)
        xml=z.read(sheet)
    _check(b'<!' not in xml and b'\x00' not in xml and not re.search(br'<(?:\w+:)?f(?:\s|/|>)',xml))
    fields={}
    index=0
    for _,row in XML.iterparse(BytesIO(xml)):
        if row.tag.rsplit('}',1)[-1]!='row':
            continue
        index+=1
        _check(index<=receipt.MAX_ROWS+1 and row.get('r')==str(index))
        selected={}
        for cell in row:
            ref=cell.get('r','')
            col=ref.rstrip('0123456789')
            _check(ref==col+str(index))
            if index==1:
                label=''.join(cell.itertext()).strip()
                if label in FIELDS:
                    _check(label not in fields.values() and col not in fields)
                    fields[col]=label
            elif col in fields:
                name=fields[col]
                text=''.join(cell.itertext()).strip()
                _check(name not in selected and len(text)<=512 and cell.get('t')!='s')
                if name in ('订单编号','网店订单号','货品编号') and text:
                    _check(cell.get('t') in ('inlineStr','str'))
                selected[name]=text
        if index==1:
            _check(set(fields.values())==set(FIELDS))
        else:
            _check(set(selected)==set(FIELDS))
            yield selected
        row.clear()
    _check(index>1)


def _project(source):
    # A merged export repeats order totals on every item. Group BEFORE
    # comparing any amount and refuse inconsistent copies of the header.
    orders=defaultdict(list)
    headers=defaultdict(set)
    blocked=set()
    for r in source:
        no=r['订单编号']
        _check(no and no.isprintable())
        if not r['网店订单号'] or r['订单状态']!='已完成' or r['赠品'] not in ('是','否'):
            blocked.add(no)
            continue
        amount=r['供应商结算金额']
        paid=r['收款金额']
        try:
            cents=receipt._number(amount,100) if amount else None
            has_payment=bool(paid and receipt._number(paid,100))
            headers[no].add((r['网店订单号'],cents,has_payment,bool(r['收款状态']),bool(r['结算时间']),bool(r['发票号码'])))
            if r['赠品']=='是':
                continue
            qty=receipt._number(r['数量'])
            _check(qty>0 and r['货品编号'] and r['货品名称'])
            orders[no].append(_hash(r['货品编号'],r['货品名称'],r['规格'],qty,
                                    receipt._number(r['单价'],100),receipt._number(r['金额'],100)))
        except ValueError:
            blocked.add(no)
    groups={}
    for no,items in orders.items():
        if no in blocked or len(headers[no])!=1 or len(set(items))!=len(items):
            continue
        (web,cents,*flags),=headers[no]
        pair=_hash(no,web)
        groups[pair]=[sorted(items),bool(cents),_hash(pair,cents),*flags]
    return groups


def _document(raw):
    doc=dict(format=FORMAT,source=sha256(raw).hexdigest(),orders=_project(_rows(raw)))
    _check(doc['orders'] and len(json.dumps(doc))<=supplier_catalog.MAX_BYTES)
    return doc


def publish(workbook,folder):
    doc=_document(supplier_catalog._read(Path(workbook)))
    store(Path(folder),FILE,doc)
    return len(doc['orders'])


def compare(folder,rows,groups,matched,*,confirmed=None):
    """Match all non-gift lines and reconcile once per unique receipt, never write any price."""
    names=('export_orders','supplier_hint_orders','corroborated_orders','payment_hint_orders',
           'payment_state_orders','settlement_time_orders','invoice_number_orders')
    empty=dict.fromkeys((*names,'corroborated_lines'),None)
    path=folder/FILE
    if not path.exists() and not path.is_symlink():
        return dict(empty,export_state='missing')
    try:
        doc=json.loads(supplier_catalog._read(path,private=True),object_pairs_hook=local_platform_after._uniq)
        _check(set(doc)=={'format','source','orders'} and doc['format']==FORMAT and DIGEST.fullmatch(doc['source']))
        data=doc['orders']
        _check(type(data) is dict and 0<len(data)<=receipt.MAX_ROWS)
        for pair,(items,positive,digest,*flags) in data.items():
            _check(DIGEST.fullmatch(pair) and DIGEST.fullmatch(digest) and type(items) is list and items
                   and all(DIGEST.fullmatch(i) for i in items) and sorted(set(items))==items
                   and type(positive) is bool and len(flags)==4 and all(type(f) is bool for f in flags))
        links=defaultdict(list)
        if matched is not None:
            records=json.loads(supplier_catalog._read(folder/receipt.FILE,private=True),object_pairs_hook=local_platform_after._uniq)
            receipt.validate(records)
            for pair,product,_,_,amount,_ in records['links']:
                links[pair].append((product,amount))
        counts=dict.fromkeys(names,0)
        found=set()
        for keys in groups.values():
            order=[rows[k] for k in keys]
            pair=_hash(order[0]['order_no'],order[0]['web_order_no'])
            if pair not in data:
                continue
            items,positive,digest,*flags=data[pair]
            signatures=sorted(_hash(r['sku'],r['goods_name'],r['spec'],r['qty'],r['source_sale_unit_cents'],r['sale_cents']) for r in order)
            if items!=signatures:
                continue
            counts['export_orders']+=1
            counts['supplier_hint_orders']+=int(positive)
            for field,present in zip(names[3:],flags):
                counts[field]+=int(present)
            if not positive or matched is None or not all(k in matched for k in keys):
                continue
            # Even a matched item cannot explain a repeated or extra supplier line.
            expected=sorted(_hash(r['sku'],r['spec'],r['qty']) for r in order)
            if expected!=sorted(product for product,_ in links[pair]):
                continue
            amount=sum(value for _,value in links[pair])
            if amount>0 and digest==_hash(pair,amount):
                counts['corroborated_orders']+=1
                found.update(keys)
        if matched is None:
            counts['corroborated_orders']=None
        if confirmed is not None:
            confirmed.update(found)
        return dict(counts,corroborated_lines=len(found) if matched is not None else None,export_state='ready')
    except (ValueError,TypeError,KeyError,AttributeError,OSError,RecursionError,OverflowError):
        return dict(empty,export_state='invalid')
