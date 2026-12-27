"""Read the domestic Jackyun supplier price *catalogue*, not purchase orders.

The export lacks supplier ID, document number and validity interval. It can
locate products for a human to review, never establish a historical unit cost.
Run python3 -B -m qa.supplier_catalog with the original Jackyun XLSX.
"""
import argparse
from collections import Counter, defaultdict
from decimal import Decimal
from hashlib import sha256
from io import BytesIO
import json
import os
from pathlib import Path
import re
import stat
from xml.etree import ElementTree as XML
from zipfile import ZipFile, BadZipFile

import order_snapshot as snap
import sales_pricing
from jky_local_catalog import store
from qa import local_wms, local_platform_after

FILE='supplier-catalog.json'
FORMAT='jackyun.supplier-catalog.v1'
PRIVATE=Path(__file__).resolve().parents[1]/'data'/'jky-private'
HEADERS='价格类型 当前生效 默认供应商 供应商货号 货品编号 货品名称 规格 单位 条码 供应商报价(含税) 币种 税率(%) 备注'.split()
FIELDS='type active default_vendor sku name spec unit barcode reference currency tax'.split()
IDENTITY=('sku','name','spec','barcode','unit')
SHEET='xl/worksheets/sheet1.xml'
MAX_BYTES=8*1024*1024
MAX_LINES=10000


def _check(ok):
    if not ok:
        raise ValueError('供应商价目文件格式或来源不符，请核对原始导出')


def _stamp(info):
    return info.st_dev,info.st_ino,info.st_size,info.st_mtime_ns,info.st_ctime_ns


def _read(file,*,private=False):
    if private:
        local_wms._private_file(file)
    with open(file,'rb',opener=lambda p,f:os.open(p,f|os.O_NOFOLLOW|os.O_NONBLOCK)) as src:
        st=os.fstat(src.fileno())
        _check(stat.S_ISREG(st.st_mode) and st.st_uid==os.geteuid() and st.st_nlink==1
               and 0<st.st_size<=MAX_BYTES and (not private or not st.st_mode&0o077))
        raw=src.read(MAX_BYTES+1)
        _check(len(raw)==st.st_size and _stamp(st)==_stamp(os.fstat(src.fileno()))==_stamp(file.lstat()))
    return raw


def _validate(doc):
    _check(set(doc)=={'format','source_sha256','loaded_at','rows'} and doc['format']==FORMAT
           and re.fullmatch('[0-9a-f]{64}',doc['source_sha256'])
           and snap.date_time(doc['loaded_at'])<=snap._now()
           and type(doc['rows']) is list and 0<len(doc['rows'])<=MAX_LINES)
    for row in doc['rows']:
        _check(set(row)==set(FIELDS) and all(type(v) is str and len(v)<=256
               and v.isprintable() and v==v.strip() for v in row.values()))
        _check(row['active'] in ('是','否') and row['default_vendor'] in ('是','否'))
        for key,limit in (('reference',10**9),('tax',100)):
            value=row[key]
            _check(re.fullmatch(r'[0-9]{1,10}(?:\.[0-9]{1,8})?',value) and Decimal(value)<=limit)
    return doc['rows']


def parse(file):
    raw=_read(file)
    with ZipFile(BytesIO(raw)) as z:
        names=z.namelist()
        _check(len(names)==len(set(names))<=64
               and [k for k in names if k.startswith('xl/worksheets/')] == [SHEET]
               and not any(k.startswith('xl/externalLinks/') or k.endswith('.bin') for k in names)
               and z.getinfo(SHEET).file_size<=MAX_BYTES)
        xml=z.read(SHEET)
    _check(b'<!' not in xml and b'\x00' not in xml)
    root=XML.fromstring(xml)
    _check(root.find('.//{*}f') is None and root.find('.//{*}mergeCells') is None)
    cells=root.findall('{*}sheetData/{*}row')
    _check(1<len(cells)<=MAX_LINES+1)
    records=[]
    for number,row in enumerate(cells,1):
        _check(row.get('r')==str(number) and len(row)==len(HEADERS))
        values=[]
        for i,c in enumerate(row):
            _check(c.get('r')==chr(65+i)+str(number))
            # Keep identifiers as text: no lost leading zeros or rounded barcodes.
            numeric=number>1 and i in (9,11)
            _check(c.get('t')==('n' if numeric else 'inlineStr'))
            values.append(''.join(c.itertext()))
        if number==1:
            _check(values==HEADERS)
        else:
            # Drop vendor item numbers and free-form remarks; neither identifies an order.
            records.append(dict(zip(FIELDS,values[:3]+values[4:12])))
    doc=dict(format=FORMAT,source_sha256=sha256(raw).hexdigest(),loaded_at=str(snap._now()),rows=records)
    _validate(doc)
    return doc


def publish(file,folder=PRIVATE):
    doc=parse(Path(file))
    if folder.exists():
        _check(not folder.is_symlink() and folder.stat().st_uid==os.geteuid() and not folder.stat().st_mode&0o077)
    if os.path.lexists(folder/FILE):
        local_wms._private_file(folder/FILE)
    store(folder,FILE,doc)
    _check(stat.S_IMODE((folder/FILE).lstat().st_mode)==0o600)
    return len(doc['rows'])


def _stats(doc,orders,units,overlap,include_groups):
    rows=_validate(doc)
    stats=dict(state='ready',loaded_at=doc['loaded_at'],rows=len(rows),active=0,eligible=0,
               default_rows=0,zero_rows=0,covered=0,direct=0,restored=0,warnings=0,ambiguous=0,overlap=0)
    index=defaultdict(list)
    for row in rows:
        stats['default_rows']+=int(row['default_vendor']=='是')
        stats['zero_rows']+=int(Decimal(row['reference'])==0)
        if row['active']!='是':
            continue
        stats['active']+=1
        if row['type']!='普通' or row['currency']!='人民币' or Decimal(row['reference'])<=0:
            continue
        key=tuple(row[k] for k in IDENTITY)
        if any(s.casefold() in ('','0','-','—','unknown','null','待核','未知') for s in key):
            continue
        stats['eligible']+=1
        index[key].append(row['reference'])
    stats['sku_count']=len({r['sku'] for r in rows if r['sku']})
    stock=defaultdict(list)
    for (sku,name,spec,barcode,sku_id),choices in units.items():
        if barcode and sku_id:
            stock[sku,name,spec].append((barcode,choices))
    groups=defaultdict(Counter)
    for line_id,row in orders.items():
        if (row['gift']!=0 or row.get('combo_role') or row.get('combo_sku')
                or row.get('goods_type','').startswith('组合装')):
            continue
        key=row['sku'],row['goods_name'],row['spec']
        barcode,unit=row['barcode'],row['unit']
        direct=bool(barcode and unit)
        if not direct:
            # An exact, unique stock variant can only fill absent dimensions.
            variants=[v for v in stock.get(key,()) if not barcode or barcode==v[0]]
            if len(variants)!=1 or len(variants[0][1])!=1 or unit and unit not in variants[0][1]:
                continue
            barcode=variants[0][0]
            unit=next(iter(variants[0][1]))
        product=(*key,barcode,unit)
        prices=index.get(product,())
        if len(prices)!=1:
            stats['ambiguous']+=int(len(prices)>1)
            continue
        kind='direct' if direct else 'restored'
        issues=sales_pricing.source_issues(row)
        stats[kind]+=1
        stats['covered']+=1
        stats['overlap']+=int(line_id in overlap)
        stats['warnings']+=int(bool(issues))
        detail=groups[product]
        detail['lines']+=1
        detail[kind]+=1
        detail['warnings']+=int(bool(issues))
        detail.update(issues)
    stats['matched_skus']=len({key[0] for key in groups})
    if include_groups:
        stats['groups']=[]
        for key,group in sorted(groups.items(),key=lambda kv:(-kv[1]['lines'],kv[0]))[:50]:
            sku,name,spec,_,unit=key
            counts={k:group.pop(k,0) for k in ('lines','warnings','direct','restored')}
            stats['groups'].append(dict(sku=sku,name=name,spec=spec,unit=unit,
                                        reference=index[key][0],issues=dict(group),**counts))
    return stats


def read(folder,orders,units,*,overlap=(),include_groups=False):
    file=folder/FILE
    if not os.path.lexists(file):
        return dict(state='missing')
    try:
        doc=json.loads(_read(file,private=True),object_pairs_hook=local_platform_after._uniq)
        return _stats(doc,orders,units,overlap,include_groups)
    except (ValueError,KeyError,TypeError,ArithmeticError,OSError,RecursionError,AttributeError):
        return dict(state='invalid')


if __name__=='__main__':
    cli=argparse.ArgumentParser(description='核对吉客云供应商价目，仅保存私有商品参考')
    cli.add_argument('xlsx',type=Path)
    try:
        print('本机供应商价目行数',publish(cli.parse_args().xlsx))
    except (ValueError,KeyError,OSError,XML.ParseError,BadZipFile):
        raise SystemExit('未导入，请核对私有目录和原始供应商报价工作簿') from None
