"""Finance-only invoice name exceptions. Filter before paging, sharing one inventory index."""
import os
import re
from pathlib import Path
import invoice_aliases as aliases
import invoice_names
import order_snapshot as orders

STATES = ('check', 'waiting', 'matched', 'closed')


def classify(info):
    # Missing paperwork is different from conflicting evidence. No suggestions
    # become approved mappings or actual receipts merely by entering this view.
    if info['issue'] == '订单取消或取消中':
        return 'closed', '已取消或取消中'
    if info['issue']:
        return 'check', info['issue']
    if info['draft']:
        return 'check', '草稿待核对'
    if info['mapped']:
        return 'matched', '映射已审'
    if info['incoming'] and not info['recorded']:
        return 'check', '品名建议待审'
    if info['recorded'] and not info['exempt'] and info['incoming']!=info['outgoing']:
        return 'check', '进销项异名'
    if info['exempt']:
        return 'matched', '无需销项票'
    if not info['recorded']:
        return 'waiting', '待收进项'
    return 'matched', '票名一致'


def read(db, data):
    scope = data.get('name_scope', 'all')
    if scope not in ('all', *STATES):
        raise ValueError('未知品名筛选')
    raw = str(data.get('offset',0))
    if not re.fullmatch('[0-9]{1,6}',raw) or int(raw)>orders.MAX_LINES:
        raise ValueError('无效分页')
    offset = int(raw)
    path = os.getenv('ERP_JKY_ORDERS_FILE')
    filters = dict(q=data.get('q',''),until=data.get('until'),client=data.get('client',''),ledger=db)
    if 'name_scope' not in data:  # legacy API: avoid a scan for single page comparisons
        page=orders.page(path,offset=offset,**filters)
        aliases.alignment(db,page)
        return page
    def stamp():
        if not path:
            return None
        try:
            meta = Path(path).stat()
            return meta.st_dev,meta.st_ino,meta.st_mtime_ns,meta.st_size
        except OSError:
            return None
    origin=stamp()
    page=orders.page(path,limit=20000,**filters)
    if page['state'] not in ('ready','stale'):
        return page
    try:
        stock=aliases.Inventory(invoice_names._products())
    except ValueError as exc:
        stock=aliases.Inventory({})
        page['stock_error']=str(exc)
    counts=dict.fromkeys(STATES,0)
    kept, numbers, matched = [],set(),0
    block=page
    while True:
        rows=block['rows']
        for start in range(0,len(rows),300):
            chunk=rows[start:start+300]
            aliases.alignment(db,dict(rows=chunk,state=page['state']),stock=stock)
            for row in chunk:
                info=row['alignment']
                state,label=classify(info)
                counts[state]+=1
                if scope!='all' and state!=scope:
                    continue
                if offset<=matched<offset+orders.PAGE_SIZE:
                    info.update(queue=state,label=label)
                    kept.append(row)
                numbers.add(row['order_no'])
                matched+=1
        if block['next_offset'] is None:
            break
        block=orders.page(path,limit=20000,offset=block['next_offset'],**filters)
        if block['state']!=page['state'] or stamp()!=origin:
            raise ValueError('销售快照已更新，请重新核对')
    if stamp()!=origin or sum(counts.values())!=page['total']:
        raise ValueError('销售快照已变更，请重新核对')
    counts['all']=page['total']
    page.update(name_scope=scope,name_counts=counts,offset=offset,limit=orders.PAGE_SIZE,
                total=matched,order_count=len(numbers),rows=kept,
                next_offset=offset+orders.PAGE_SIZE if matched>offset+orders.PAGE_SIZE else None)
    return page
