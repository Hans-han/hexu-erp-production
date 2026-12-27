"""Read a single Jackyun warehouse XLSX as a separate, partial observation.

The workbook has no numeric owner ID or verified inventory-as-of field.
It never replaces API quantities, proves absence outside its rows or supplies
an unreserved pending count. No workbook names, titles or owner text are stored.
"""
import argparse
from datetime import datetime
import hashlib
import io
import json
import os
from pathlib import Path
import re
import stat
from xml.etree import ElementTree as ET
from zipfile import ZipFile, BadZipFile

import jackyun_api
import order_snapshot as snap
from qa import jky_full_stock as stock,local_restock_evidence as supply
from sales_pricing import valid_barcode

FILE='restock-web.json'
TYPE='jackyun-warehouse-review.v1'
KEYS=('仓库','货品编号','货品名称','规格','条码','单位')
STOCK_KEYS=('warehouseName','goodsNo','goodsName','skuName','skuBarcode','unitName')
AMOUNTS=('库存数量','可用库存','锁定待发','采购在途')
REQUIRED=(*KEYS,*AMOUNTS,'货主','货品类型','渠道预留','入库申请','出库申请')
MAX_BYTES=4*1024*1024


def require(ok):
    if not ok:
        raise ValueError('分仓库存来源、时点或商品标识待核')


def _text(x):
    return type(x) is str and 0<len(x)<=512 and x.isprintable() and x.strip()==x


def _number(s):
    require(type(s) is str and re.fullmatch(r'-?[0-9]{1,10}(?:\.0+)?',s))
    return int(s.split('.')[0])


def _xml(z,name):
    content=z.read(name)
    require(b'<!' not in content and b'\0' not in content)
    return ET.fromstring(content)


def _workbook(blob):
    with ZipFile(io.BytesIO(blob)) as z:
        files=z.infolist()
        require(len(files)<80 and sum(f.file_size for f in files)<=16*MAX_BYTES
                and len(set(z.namelist()))==len(files)
                and [x for x in z.namelist() if re.fullmatch(r'xl/worksheets/sheet\d+\.xml',x)]==['xl/worksheets/sheet1.xml'])
        root=_xml(z,'xl/worksheets/sheet1.xml')
        require(root.find('{*}mergeCells') is None)
        fields={}
        rows=root.findall('{*}sheetData/{*}row')
        require(1<len(rows)<=10001)
        for i,row in enumerate(rows,1):
            require(row.get('r')==str(i) and row.get('hidden','0') in ('0','false'))
            cells={}
            for c in row:
                m=re.fullmatch(r'([A-Z]{1,3})'+str(i),c.get('r',''))
                require(m and m[1] not in cells and c.find('{*}f') is None
                        and c.get('t','n') in ('inlineStr','n'))
                cells[m[1]]=''.join(c.itertext())
                if i>1 and fields.get(m[1]) in (*KEYS,'货主'):
                    require(c.get('t')=='inlineStr')
            if i==1:
                fields={k:v for k,v in cells.items() if v in REQUIRED}
                require(len(fields)==len(REQUIRED) and set(fields.values())==set(REQUIRED))
                continue
            require(set(fields).issubset(cells))
            yield {v:cells[k] for k,v in fields.items()}


def _key(row):
    return tuple(row[k] for k in STOCK_KEYS)


def _identity(row):
    return hashlib.sha256(json.dumps([row['ownerId'],row['warehouseId'],row['skuId'],*_key(row)],
                                       ensure_ascii=False,separators=(',',':')).encode()).hexdigest()


def _parse(blob,downloaded,catalog):
    require(len({s['ownerId'] for s in catalog['rows']})==1)
    by_goods={}
    for s in catalog['rows']:
        by_goods[_key(s)]=s if _key(s) not in by_goods else None
    owners=set()
    matched={}
    for row in _workbook(blob):
        owners.add(row['货主'])
        require(len(owners)==1 and _text(row['货主']) and row['货品类型']=='成品')
        key=tuple(row[k] for k in KEYS)
        ref=by_goods.get(key)
        require(ref and all(_text(v) for v in key) and valid_barcode(row['条码']))
        ident=_identity(ref)
        require(ident not in matched)
        values=[_number(row[k]) for k in AMOUNTS]
        require(values[0]-values[2]==values[1] and min(values[2:])>=0 and
                all(_number(row[k])==0 for k in ('渠道预留','入库申请','出库申请')))
        matched[ident]=values
    return dict(format=TYPE,downloaded_at=downloaded,source_sha256=hashlib.sha256(blob).hexdigest(),
                stock_sha256=supply.fingerprint(catalog),rows=matched)


def ingest(path,root):
    path,root=Path(path),Path(root)
    require(path.suffix.lower()=='.xlsx' and not root.is_symlink() and root.is_dir()
            and root.stat().st_uid==os.geteuid() and not root.stat().st_mode&0o077)
    with open(path,'rb',opener=lambda p,f:os.open(p,f|os.O_NOFOLLOW|os.O_NONBLOCK)) as fh:
        info=os.fstat(fh.fileno())
        require(stat.S_ISREG(info.st_mode) and info.st_uid==os.geteuid() and 0<info.st_size<=MAX_BYTES)
        blob=fh.read(MAX_BYTES+1)
        require(len(blob)==info.st_size and os.fstat(fh.fileno()).st_mtime_ns==info.st_mtime_ns)
    downloaded=datetime.fromtimestamp(info.st_mtime,jackyun_api.BEIJING).strftime('%Y-%m-%d %H:%M:%S')
    catalog=stock._stock(stock._read(root/'stock.json'))
    require(snap.date_time(downloaded)<=snap._now() and downloaded>=catalog['end'])
    obj=_parse(blob,downloaded,catalog)
    require(catalog==stock._stock(stock._read(root/'stock.json')))
    payload=json.dumps(obj,separators=(',',':')).encode()
    with open(root/FILE,'xb',opener=lambda p,f:os.open(p,f|os.O_NOFOLLOW,0o600)) as out:
        out.write(payload)
    return len(obj['rows'])


def read(root,catalog,digest):
    """A changed stock catalog invalidates the entire observation."""
    path=Path(root)/FILE
    if not path.exists() and not path.is_symlink():
        return {},None
    try:
        doc=json.loads(supply._bytes(path),object_pairs_hook=jackyun_api._unique,
                       parse_constant=jackyun_api._reject_constant)
        require(doc['format']==TYPE and re.fullmatch('[0-9a-f]{64}',doc['source_sha256'])
                and digest==doc['stock_sha256'] and catalog['end']<=doc['downloaded_at']
                and snap.date_time(doc['downloaded_at'])<=snap._now() and isinstance(doc['rows'],dict))
        index={}
        for s in catalog['rows']:
            ident=_identity(s)
            if ident not in doc['rows']:
                continue
            v=doc['rows'][ident]
            require(type(v) is list and len(v)==4 and all(type(n) is int and abs(n)<10**10 for n in v)
                    and min(v[2:])>=0 and v[0]-v[2]==v[1])
            previous=(s['currentQuantity'],s['useQuantity'],s['lockedQuantity'])
            index[s['ownerId'],s['warehouseId'],s['skuId']]=dict(current=v[0],available=v[1],locked=v[2],
                purchasing=v[3],changed=tuple(v[:3])!=previous,
                purchase_conflict=s.get('purchasingQuantity') is not None and s['purchasingQuantity']!=v[3])
        require(len(index)==len(doc['rows']) and index)
        return index,dict(state='partial',downloaded_at=doc['downloaded_at'],rows=len(index),
                          warehouses=len({k[1] for k in index}),
                          changed=sum(v['changed'] for v in index.values()))
    except (OSError,KeyError,TypeError,ValueError,AttributeError,OverflowError,RecursionError):
        return {},dict(state='invalid')


if __name__=='__main__':
    parser=argparse.ArgumentParser(description='将分仓库存 XLSX 只读核对结果存为独立的私有证据索引')
    parser.add_argument('file',type=Path)
    parser.add_argument('folder',type=Path)
    args=parser.parse_args()
    try:
        print('导出行已对应',ingest(args.file,args.folder))
    except (OSError,KeyError,ValueError,TypeError,BadZipFile,ET.ParseError,OverflowError):
        parser.exit(1,'新增分仓凭据失败，请核对已有索引、目录与导出范围。\n')
