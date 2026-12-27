"""Private, offline projection of the two Jackyun pending purchase exports.

Only exact identity fingerprints and settlement remainders are retained.
The worksheets contain no audited unit cost or tax-inclusive transaction
price. Neither a positive nor a zero remainder certifies an acquisition price.
"""
import argparse
from collections import Counter, defaultdict
from datetime import datetime, timedelta
from decimal import Decimal, ROUND_HALF_UP
from hashlib import sha256
from io import BytesIO
import json
import os
from pathlib import Path
import re
import stat
from xml.etree import ElementTree as XML
from zipfile import BadZipFile, ZipFile

from jky_local_catalog import store
import order_snapshot as snap
import sales_pricing
from qa import local_platform_after, local_wms, supplier_catalog

FILE='pending-receipts.json'
FORMAT='jackyun.pending-receipts.v1'
COMMON='出入库单号 出入库类型 出入库时间 出入库原因 仓库 关联单号 外部单号 来源单号 收货单号 销售渠道 供应商 公司'.split()
TAIL='制单人 申请人 申请部门 申请公司 标记 收发备注 备注'.split()
HEADERS=COMMON+'核算状态 修改过入库价 结算状态'.split()+TAIL
DETAILS=COMMON+TAIL+'货品编号 货品名称 规格 条码 采购单号 单位 数量 已结算数量 剩余结算数量 剩余结算金额 供应商货号（即采即发） 货品标记'.split()
MAX_ROWS=60000
MAX_ARCHIVE=16*1024*1024
MAX_XML=96*1024*1024
DIGEST=re.compile('[a-f0-9]{64}')


def _check(ok):
    if not ok:
        raise ValueError('采购待结算文件、主从对应或金额异常，请核对同一范围的原始文件')


def _hash(*fields):
    return sha256(json.dumps(fields,ensure_ascii=False,separators=(',',':')).encode()).hexdigest()


def _date(value):
    if re.fullmatch(r'[0-9]{5}(?:\.[0-9]{1,16})?',value):
        # The detail workbook stores Excel 1900-system dates, not Unix time.
        seconds=int((Decimal(value)*86400).to_integral_value(rounding=ROUND_HALF_UP))
        value=str(datetime(1899,12,30)+timedelta(seconds=seconds))
    return str(snap.date_time(value))


def _table(raw,columns):
    with ZipFile(BytesIO(raw)) as z:
        names=z.namelist()
        sheet=supplier_catalog.SHEET
        _check(len(names)==len(set(names))<=64 and
               [n for n in names if n.startswith('xl/worksheets/')]==[sheet]
               and not any(n.endswith('.bin') or n.startswith('xl/externalLinks/') for n in names)
               and z.getinfo(sheet).file_size<MAX_XML and z.getinfo('xl/workbook.xml').file_size<100000)
        workbook=z.read('xl/workbook.xml')
        _check(not re.search(br'date1904\s*=\s*["\x27](1|true)',workbook,re.I))
        xml=z.read(sheet)
    _check(b'<!' not in xml and b'\x00' not in xml and not re.search(br'<(?:\w+:)?f(?:\s|/|>)',xml))
    count=0
    for _,element in XML.iterparse(BytesIO(xml)):
        if element.tag.rsplit('}',1)[-1]!='row':
            continue
        count+=1
        _check(count<=MAX_ROWS+1 and element.get('r')==str(count) and len(element)==len(columns))
        values=[]
        for i,c in enumerate(element):
            col=chr(65+i) if i<26 else 'A'+chr(65+i-26)
            _check(c.get('r')==col+str(count))
            text=''.join(c.itertext())
            # Never coerce IDs, especially long external order numbers, from numeric cells.
            _check((c.get('t')=='inlineStr' or not text and c.get('t') is None
                   or count>1 and col in ('C','Z','AA','AB','AC') and c.get('t')=='n') and len(text)<=4096)
            values.append(text)
        if count==1:
            _check(values==columns)
        else:
            values[2]=_date(values[2])
            _check(all(v and v.isprintable() and v==v.strip() for v in
                       (values[n] for n in (0,1,2,4,5,6,8,9,10,11))))
            _check(values[1]=='采购入库' and values[5]==values[8])
            yield values
        element.clear()
    _check(count>1)


def _number(text,scale=1):
    _check(re.fullmatch(r'[0-9]{1,12}(?:\.[0-9]{1,8})?',text))
    n=Decimal(text)*scale
    _check(n==int(n) and 0<=n<=10**12)
    return int(n)


def parse(header_path,detail_path):
    heads={}
    used=set()
    times=[]
    header=supplier_catalog._read(Path(header_path))
    detail=supplier_catalog._read(Path(detail_path))
    waiting=uncosted=0
    for row in _table(header,HEADERS):
        _check(row[0] not in heads and row[12] and row[14])
        heads[row[0]]=_hash(*row[:12])
        times.append(row[2])
        waiting+=int(row[14]=='结算等待')
        uncosted+=int(row[12]=='未成本核算')
    links=[]
    for row in _table(detail,DETAILS):
        _check(heads.get(row[0])==_hash(*row[:12]))
        used.add(row[0])
        sku,name,spec,barcode,po,unit=row[19:25]
        _check(all(v and v==v.strip() and v.isprintable() for v in (sku,name,spec,barcode,unit)))
        qty,paid,left=map(_number,row[25:28])
        _check(qty>0 and paid+left==qty)
        remaining=_number(row[28],100)
        # Dual numbers, line dimensions, then independent product and warehouse check.
        # Never save operator, supplier, firm, channel or order identifiers as text.
        links.append([_hash(row[5],row[6]),_hash(sku,spec,qty),
                      _hash(name,barcode,unit,row[4],row[9]),row[2],remaining,bool(po)])
    _check(heads.keys()==used)
    doc=dict(format=FORMAT,loaded_at=str(snap._now()),start=min(times),end=max(times),headers=len(heads),
             header_sha256=sha256(header).hexdigest(),detail_sha256=sha256(detail).hexdigest(),
             waiting=waiting,requires_costing=uncosted,links=links)
    validate(doc)
    return doc


def validate(doc):
    _check(set(doc)=={'format','loaded_at','start','end','headers','header_sha256','detail_sha256',
                      'waiting','requires_costing','links'} and doc['format']==FORMAT
           and DIGEST.fullmatch(doc['header_sha256']) and DIGEST.fullmatch(doc['detail_sha256'])
           and snap.date_time(doc['start'])<=snap.date_time(doc['end'])<=snap.date_time(doc['loaded_at'])<=snap._now()
           and type(doc['links']) is list and type(doc['headers']) is int
           and 0<doc['headers']<=len(doc['links'])<=MAX_ROWS
           and all(type(doc[k]) is int and 0<=doc[k]<=doc['headers'] for k in ('waiting','requires_costing')))
    times=set()
    for pair,product,identity,received,remaining,po in doc['links']:
        _check(all(DIGEST.fullmatch(v) for v in (pair,product,identity))
               and type(remaining) is int and 0<=remaining<=10**12 and type(po) is bool)
        times.add(received)
    _check(min(times)==doc['start'] and max(times)==doc['end'])
    for value in times:
        snap.date_time(value)
    _check(sum(r[4] for r in doc['links'])<2**53)


def publish(header_path,detail_path,folder=supplier_catalog.PRIVATE):
    doc=parse(header_path,detail_path)
    _check(len(json.dumps(doc,separators=(',',':')))<MAX_ARCHIVE)
    if folder.exists():
        _check(not folder.is_symlink() and folder.stat().st_uid==os.geteuid() and not folder.stat().st_mode&0o077)
    if os.path.lexists(folder/FILE):
        local_wms._private_file(folder/FILE)
    store(folder,FILE,doc)
    _check(stat.S_IMODE((folder/FILE).lstat().st_mode)==0o600)
    return doc['headers'],len(doc['links'])


def _stats(doc,orders,refs,*,decisions=None):
    validate(doc)
    lookup=defaultdict(list)
    pair_counts=Counter()
    for pair,product,identity,received,amount,po in doc['links']:
        lookup[pair,product].append((identity,received,amount))
        pair_counts[pair]+=1
    result={k:doc[k] for k in ('start','end','headers','waiting','requires_costing','loaded_at')}
    amounts=[r[4] for r in doc['links']]
    result.update(state='ready',details=len(amounts),has_unit_price=False,
                  purchase_number_lines=sum(r[5] for r in doc['links']),
                  remaining_cents=sum(amounts),positive_lines=sum(v>0 for v in amounts),
                  zero_lines=amounts.count(0))
    stock=defaultdict(list)
    for (sku,name,spec,barcode,sku_id),units in refs.units.items():
        if barcode and sku_id:
            stock[sku,name,spec].append((barcode,units))
    def key(row):
        return (_hash(row['order_no'],row['web_order_no']),_hash(row['sku'],row['spec'],row['qty']))
    repeats=Counter(key(row) for row in orders.values())
    covered=set()
    stats=Counter(dict.fromkeys(('dual_lines','candidate_lines','matched','direct','restored','ambiguous',
                                 'conflicts','unmatched','matched_positive','matched_zero',
                                 'matched_remaining_cents','warnings'),0))
    # Keep one classification path for counters and drill-down. Never put
    # receipt IDs, amounts or internal matching fingerprints in decisions.
    def mark(line_id,kind,reason):
        stats[kind]+=1
        if decisions is not None:
            decisions[line_id]=(kind,reason)
    for line_id,row in orders.items():
        # Aggregate-only callers can supply ordinal keys, while drill-down
        # passes a real line-ID index and must never attach to another row.
        if isinstance(line_id,str) and row.get('line_id',line_id)!=line_id:
            mark(line_id,'conflicts','销售明细 ID 与原始记录不一致')
            continue
        if not row['order_no'] or not row['web_order_no']:
            mark(line_id,'unmatched','缺网店订单号' if not row['web_order_no'] else '缺吉客云订单编号')
            continue
        pair,product=key(row)
        stats['dual_lines']+=int(pair in pair_counts)
        candidates=lookup.get((pair,product))
        if not candidates:
            mark(line_id,'unmatched','缺网店订单号' if not row['web_order_no'] else
                 '双单号一致，货号、规格或数量不符' if pair in pair_counts else '采购入库未找到相同双单号')
            continue
        stats['candidate_lines']+=1
        if repeats[pair,product]!=1 or len(candidates)!=1:
            mark(line_id,'ambiguous','销售单有重复商品行，需核对分摊' if repeats[pair,product]!=1 else
                 '对应多行采购入库，需核对分摊')
            continue
        identity,received,cents=candidates[0]
        origin=(row['order_no'],row['web_order_no'],row['sku'],row['spec'],row['qty'])
        web=refs.lines.get(origin,())
        if row['gift']!=0:
            conflict='需确认是否赠品'
        elif row.get('combo_role') or row.get('combo_sku') or row.get('goods_type','').startswith('组合装'):
            conflict='组合装需核对母子件分摊'
        elif len(web)!=1:
            conflict='销售导出有多条相同明细' if web else '销售导出缺对应商品行'
        elif web[0].get('商品行 ID') and web[0]['商品行 ID']!=row.get('line_id',line_id):
            conflict='销售导出明细 ID 不一致'
        elif web[0].get('网店子订单号') and web[0]['网店子订单号']!=row.get('web_sub_order_no'):
            conflict='销售导出网店子订单号不一致'
        elif web[0]['订单状态']!='已完成':
            conflict='销售导出未确认完单'
        elif not web[0]['销售渠道']:
            conflict='销售导出缺销售渠道'
        elif not row['warehouse_name']:
            conflict='销售单缺仓库名称'
        elif not row['ordered_at'] or row['ordered_at']>received:
            conflict='入库早于下单' if row['ordered_at'] else '销售单缺下单时间'
        else:
            conflict=''
        if conflict:
            mark(line_id,'conflicts',conflict)
            continue
        barcode,unit=row['barcode'],row['unit']
        direct=bool(barcode and unit)
        if not direct:
            choices=[v for v in stock.get((row['sku'],row['goods_name'],row['spec']),())
                     if not barcode or barcode==v[0]]
            if len(choices)!=1 or len(choices[0][1])!=1 or unit and unit not in choices[0][1]:
                mark(line_id,'conflicts','库存档案无法唯一补齐条码与单位')
                continue
            barcode=choices[0][0]
            unit=next(iter(choices[0][1]))
        if _hash(row['goods_name'],barcode,unit,row['warehouse_name'],web[0]['销售渠道'])!=identity:
            mark(line_id,'conflicts','品名、条码、单位、仓库或销售渠道不一致')
            continue
        issues=sales_pricing.source_issues(row)
        mark(line_id,'matched',('已关联，'+issues[0]+'，请补采购价凭证') if issues else
             '已关联，请补采购行与含税单价' if direct else '库存补齐后已关联，请补采购行与含税单价')
        stats['direct' if direct else 'restored']+=1
        stats['matched_positive' if cents else 'matched_zero']+=1
        stats['matched_remaining_cents']+=cents
        stats['warnings']+=int(bool(issues))
        covered.add(row['order_no'])
    result.update(stats,matched_orders=len(covered))
    return result


def read(folder,orders,refs,*,decisions=None):
    file=folder/FILE
    if not os.path.lexists(file):
        return dict(state='missing')
    try:
        expected=local_wms._private_file(file)
        _check(expected[3]<=MAX_ARCHIVE)
        with open(file,'rb',opener=lambda p,f:os.open(p,f|os.O_NOFOLLOW|os.O_NONBLOCK)) as fp:
            _check(supplier_catalog._stamp(os.fstat(fp.fileno()))==expected[1:])
            raw=fp.read(expected[3]+1)
            _check(len(raw)==expected[3] and supplier_catalog._stamp(os.fstat(fp.fileno()))==expected[1:])
        classified={} if decisions is not None else None
        result=_stats(json.loads(raw,object_pairs_hook=local_platform_after._uniq),orders,refs,
                      decisions=classified)
        if decisions is not None:
            decisions.update(classified)
        return result
    except (ValueError,KeyError,TypeError,ArithmeticError,OSError,RecursionError,AttributeError):
        return dict(state='invalid')


if __name__=='__main__':
    cli=argparse.ArgumentParser(description='核对采购待结算主从工作簿，保留本机关联索引')
    cli.add_argument('header',type=Path)
    cli.add_argument('detail',type=Path)
    args=cli.parse_args()
    try:
        heads,rows=publish(args.header,args.detail)
        print('本机采购入库单',heads,'张，货品明细',rows,'行')
    except (ValueError,KeyError,OSError,XML.ParseError,BadZipFile):
        raise SystemExit('未导入，请核对同一范围的采购待结算原始文件') from None
