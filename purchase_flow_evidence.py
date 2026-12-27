"""Read-only receipt and supplier-invoice links; nothing is posted by this module."""
from collections import Counter, defaultdict
from functools import lru_cache
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal, ROUND_HALF_UP
import json
import os
import re
import stat

NAME='purchase-flow-audit.json'
LIMIT=1024*1024
CODE=re.compile(r'[A-Za-z0-9][A-Za-z0-9._+/-]{0,119}')
SALE_KEY=re.compile(r'JKY-[a-f0-9]{64}')
BEIJING=timezone(timedelta(hours=8))
IDENTITY=('sku','barcode','spec','warehouse_code','unit')
PURCHASE=('order_no','line_ref','supplier_code')


def _unique(fields):
    result=dict(fields)
    if len(result)!=len(fields):
        raise ValueError('重复字段')
    return result


def _text(value):
    return isinstance(value,str) and 0<len(value)<=120 and value.isprintable() and value==value.strip()


def _code(value):
    return isinstance(value,str) and bool(CODE.fullmatch(value))


def _day(value):
    try:
        return isinstance(value,str) and '2000-01-01'<=value<='2099-12-31' and date.fromisoformat(value).isoformat()==value
    except ValueError:
        return False


def _today():
    return datetime.now(BEIJING).date().isoformat()


def _timestamp(value):
    try:
        return (isinstance(value,str) and _day(value[:10])
                and datetime.strptime(value,'%Y-%m-%d %H:%M:%S').isoformat(sep=' ')==value)
    except ValueError:
        return False


def _stamp(info):
    return (info.st_dev,info.st_ino,info.st_size,info.st_mtime_ns,info.st_ctime_ns)


def _bounded_quantity(value):
    return type(value) is int and 0<value<=10_000_000


def _shape(row):
    return (isinstance(row,dict) and row.keys()=={'line_id','ordered_at','qty','purchase','item','receipts','invoice'}
            and isinstance(row['line_id'],str) and SALE_KEY.fullmatch(row['line_id'])
            and _timestamp(row['ordered_at'])
            and _bounded_quantity(row['qty']) and _item(row['item'])
            and isinstance(row['purchase'],dict) and row['purchase'].keys()==set(PURCHASE)
            and all(_code(x) for x in row['purchase'].values())
            and isinstance(row['receipts'],list) and len(row['receipts'])<=50
            and all(_receipt(r) for r in row['receipts'])
            and (row['invoice'] is None or _invoice(row['invoice'])))


def _item(obj):
    return (isinstance(obj,dict) and obj.keys()==set(IDENTITY)
            and all(_text(v) for v in obj.values()))


def _receipt(r):
    return (isinstance(r,dict) and r.keys()=={'number','line_ref','qty','day','item','evidence_ref'}
            and _code(r['number']) and _code(r['line_ref']) and _text(r['evidence_ref'])
            and _bounded_quantity(r['qty']) and _day(r['day']) and r['day']<=_today() and _item(r['item']))


def _invoice(r):
    return (isinstance(r,dict) and r.keys()=={'number','line_ref','supplier_name','evidence_ref'}
            and _code(r['number']) and _code(r['line_ref']) and _text(r['supplier_name']) and _text(r['evidence_ref']))


def _key(r):
    return r['number'].upper(),r['line_ref'].upper()


def _document(folder):
    path=folder/NAME
    try:
        fd=os.open(path,os.O_RDONLY|os.O_NOFOLLOW|os.O_NONBLOCK)
    except FileNotFoundError:
        return 'missing',[]
    except OSError:
        return 'invalid_source',[]
    try:
        with os.fdopen(fd,'rb') as stream:
            meta=os.fstat(stream.fileno())
            if (not stat.S_ISREG(meta.st_mode) or meta.st_uid!=os.geteuid() or meta.st_mode&0o077
                    or not 0<meta.st_size<=LIMIT or meta.st_nlink!=1):
                raise ValueError
            raw=stream.read(LIMIT+1)
            if _stamp(os.fstat(stream.fileno()))!=_stamp(meta) or _stamp(path.lstat())!=_stamp(meta):
                raise ValueError
        if len(raw)!=meta.st_size:
            raise ValueError
        doc=json.loads(raw,object_pairs_hook=_unique)
        if (not isinstance(doc,dict) or doc.keys()!={'format','source','rows'}
                or doc['format']!='erp.purchase-flow.v1' or doc['source']!='local-audited-originals'
                or not isinstance(doc['rows'],list) or len(doc['rows'])>500 or not all(_shape(r) for r in doc['rows'])):
            raise ValueError
        return 'ready',doc['rows']
    except (OSError,ValueError,TypeError,RecursionError,OverflowError):
        return 'invalid_source',[]


@lru_cache(maxsize=2)
def _index(folder, stamp, today):
    """Index the whole bounded document once per private file version and Beijing day."""
    state, rows=_document(folder)
    if state!='ready' or _stamp((folder/NAME).lstat())!=stamp or _today()!=today:
        raise ValueError('采购凭据已变化')
    allocations=defaultdict(list)
    receipts=Counter()
    invoices=Counter()
    purchases=defaultdict(set)
    issuers=defaultdict(set)
    for record in rows:
        allocations[record['line_id']].append(record)
        link=record['purchase']
        # One purchase line cannot denote two items or suppliers, even if both
        # sales have their own valid-looking receipt and invoice numbers.
        purchases[_purchase_key(link)].add((link['supplier_code'],tuple(record['item'][k] for k in IDENTITY)))
        receipts.update(_key(r) for r in record['receipts'])
        invoice=record['invoice']
        if invoice:
            invoices[_key(invoice)]+=1
            issuers[invoice['number'].upper()].add((link['supplier_code'],invoice['supplier_name']))
    return (dict(allocations),receipts,invoices,
            {key for key,items in purchases.items() if len(items)>1},
            {number for number,owners in issuers.items() if len(owners)>1})


def _purchase_key(link):
    return link['order_no'].upper(),link['line_ref'].upper()


def _unlinked(state):
    return dict(receipt={'state':state},invoice={'state':state})


def project(folder, row, purchase, formal):
    if not purchase:
        return _unlinked('awaiting_purchase')
    path=folder/NAME
    try:
        stamp=_stamp(path.lstat())
        allocations,seen,invoices,conflicts,issuers=_index(folder,stamp,_today())
        if _stamp(path.lstat())!=stamp:
            return _unlinked('invalid_source')
    except FileNotFoundError:
        return _unlinked('unlinked')
    except (OSError,ValueError):
        return _unlinked('invalid_source')
    matches=allocations.get(row['line_id'])
    if not matches:
        return _unlinked('unlinked')
    if len(matches)!=1:
        return _unlinked('conflict')
    item={k:row.get(k) for k in IDENTITY}
    allocation=matches[0]
    if (allocation['purchase']!={k:purchase.get(k) for k in PURCHASE}
            or _purchase_key(allocation['purchase']) in conflicts or not _bounded_quantity(row.get('qty'))
            or allocation['item']!=item or allocation['qty']!=row.get('qty')
            or allocation['ordered_at']!=row.get('ordered_at')):
        return _unlinked('conflict')

    receipts=allocation['receipts']
    invoice=allocation['invoice']
    qty=sum(r['qty'] for r in receipts)
    if any(seen[_key(r)]!=1 or r['item']!=item for r in receipts) or qty>allocation['qty']:
        return dict(receipt={'state':'conflict'},invoice={'state':'conflict' if invoice else 'unlinked'})
    receipt=dict(state='received' if qty==allocation['qty'] else 'partial' if qty else 'unlinked',
                 qty=qty if receipts else None,expected=allocation['qty'],
                 documents=[{k:r[k] for k in ('number','line_ref','qty','day','evidence_ref')} for r in receipts])
    outcome=dict(receipt=receipt,invoice={'state':'unlinked'})
    if not invoice:
        return outcome
    if invoices[_key(invoice)]!=1 or invoice['number'].upper() in issuers:
        outcome['invoice']={'state':'conflict'}
        return outcome
    if receipt['state']!='received':
        outcome['invoice']={'state':'pending_receipt'}
        return outcome
    if not formal:
        outcome['invoice']={'state':'pending_confirmation'}
        return outcome
    amount=int((Decimal(purchase['unit_price'])*100*qty).quantize(Decimal('1'),rounding=ROUND_HALF_UP))
    if (formal.get('confirmed') is not True or not _code(formal.get('in_no'))
            or formal['in_no'].upper()!=invoice['number'].upper()
            or formal.get('supplier')!=invoice['supplier_name'] or not _bounded_quantity(formal.get('in_qty'))
            or formal['in_qty']!=qty or type(formal.get('in_amount')) is not int
            or formal['in_amount']!=amount or formal.get('in_diff_confirmed')):
        outcome['invoice']={'state':'conflict'}
    else:
        outcome['invoice']={'state':'linked',**invoice}
    return outcome
