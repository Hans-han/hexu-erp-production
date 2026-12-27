"""Shared order-header projection for the sales collector and local monthly reader."""
import order_snapshot as snap
from sales_amounts import MAX_LINE_CENTS, _parse_cents

# No recipient, phone, address or free-form memo fields.
FIELDS = ('auditTime', 'stockoutNo', 'consignTime', 'logisticName', 'mainPostid',
          'extraLogisticNo', 'pickUpTime', 'signingTime', 'companyName', 'payment')
_LABELS = ('carrier', 'stockout_no', 'company')
_TIMES = ('shipped_at', 'picked_at', 'signed_at', 'audited_at')
_KEYS = {'order_no', 'tracking_no', 'due_cents', *_LABELS, *_TIMES}


def stamp(v):
    try:
        d=snap.date_time(v)
        return v if d.year>=2000 and d<=snap._now() else ''
    except ValueError:
        return ''


def shipping(order):
    text=snap._label
    ids=[text(order.get('mainPostid'))]
    extra=order.get('extraLogisticNo')
    if isinstance(extra,str) and len(extra)<1500:
        ids.extend(text(v) for v in extra.split(','))
    return dict(order_no=snap._text(order.get('tradeNo')),carrier=text(order.get('logisticName')),
                tracking_no=' · '.join(dict.fromkeys(v for v in ids if v and v!='0')),
                stockout_no=text(order.get('stockoutNo')),shipped_at=stamp(order.get('consignTime')),
                picked_at=stamp(order.get('pickUpTime')),signed_at=stamp(order.get('signingTime')),
                audited_at=stamp(order.get('auditTime')),company=text(order.get('companyName')),
                due_cents=_parse_cents(order.get('payment')) if order.get('chargeCurrencyCode')=='CNY' else None)


def checked(header):
    """Validate a production header, including when restarting from a checkpoint."""
    if not isinstance(header, dict) or header.keys() != _KEYS:
        raise ValueError('销售单物流字段无效')
    due = header['due_cents']
    tracking = header['tracking_no']
    if (snap._text(header['order_no']) != header['order_no']
            or any(snap._label(header[k]) != header[k] for k in _LABELS)
            or any(stamp(header[k]) != header[k] for k in _TIMES)
            or not isinstance(tracking, str) or len(tracking) > 3200
            or (tracking and not tracking.isprintable())
            or (due is not None and (type(due) is not int or not 0 <= due <= MAX_LINE_CENTS))):
        raise ValueError('销售单物流或应收信息无效')
    return header


def verify_orders(headers, rows):
    if not isinstance(headers, list) or len(headers) > snap.MAX_ORDERS:
        raise ValueError('销售单物流记录超限或格式错误')
    numbers = set()
    for header in headers:
        if not isinstance(header, dict) or not isinstance(header.get('order_no'), str):
            raise ValueError('销售单物流记录缺少订单编号')
        numbers.add(header['order_no'])
    if len(numbers) != len(headers) or numbers != {row['order_no'] for row in rows}:
        raise ValueError('销售单物流与明细未能一一对应')


def write(db, headers):
    """Use the same order-level columns for API snapshots and local exports."""
    db.execute('CREATE INDEX by_number ON lines(order_no)')
    db.execute("""CREATE TABLE delivery(
        order_no TEXT PRIMARY KEY, carrier TEXT, tracking_no TEXT, stockout_no TEXT,
        shipped_at TEXT, picked_at TEXT, signed_at TEXT, audited_at TEXT,
        company TEXT, due_cents INTEGER, source_audit TEXT, source_logistics TEXT,
        source_dispatch TEXT)""")
    defaults = dict(source_audit='', source_logistics='', source_dispatch='')
    db.executemany("""INSERT INTO delivery VALUES(
        :order_no, :carrier, :tracking_no, :stockout_no, :shipped_at, :picked_at,
        :signed_at, :audited_at, :company, :due_cents, :source_audit, :source_logistics,
        :source_dispatch)""", ({**defaults, **d} for d in headers))
