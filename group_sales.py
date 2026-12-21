"""Read-through attribution of priced Jackyun lines. Never post a second order."""
from collections import defaultdict
import json
import os

import sales_proofs
import sales_adjustments

from promotions import local_time


def _bound_items(db, items):
    """Resolve barcode/SKU ID to Jackyun goodsNo without collapsing distinct variants."""
    import inventory_catalog
    import inventory_plan
    try:
        path, version, snapshot = inventory_plan._snapshot()
        if inventory_plan._version(path) != version:
            raise ValueError
    except (OSError, ValueError):
        for item in items:
            yield item, None, '库存快照缺失或过期，未归团'
        return

    stock, variants, identities = {}, defaultdict(set), defaultdict(set)
    for row in snapshot['rows']:
        owner, warehouse, sku = inventory_catalog.dimension(row)
        stock[owner,warehouse,sku] = row
        for value in (row['goodsNo'], row['skuBarcode'], sku):
            if value:
                variants[value].add((owner,sku))
        identities[owner,sku].add(tuple(row[k] for k in
            ('goodsNo','goodsName','skuBarcode','skuName','unitName')))
    for item in items:
        owner, warehouse, sku = item['owner_id'], item['warehouse_id'], item['sku_id']
        row = stock.get((owner, warehouse, sku))
        try:
            inventory_plan._check_binding(db,item,row)
        except ValueError:
            yield item, row, '库存绑定有变化，未归团'
            continue
        if (not row['goodsNo'] or not row['goodsName'] or len(identities[owner,sku]) != 1
                or any(len(variants[key]) != 1 for key in (row['goodsNo'],item['sku']))):
            yield item, row, '货号或库存规格不唯一，未归团'
            continue
        yield item, row, ''


def attach(db, lines):
    if not lines:
        return
    index, unresolved = defaultdict(list), defaultdict(list)
    assigned = sales_proofs.assignments(db, lines)
    by_name = defaultdict(list)
    bound = []
    parties = {(line['client'],line['brand']) for line in lines}
    stamps = [local_time(line['source']['ordered_at'], '下单时间') for line in lines]
    for row in db.execute("""SELECT g.client,g.brand,i.sku,i.name AS item_name,g.code,g.name,w.starts_at,w.ends_at,
                i.warehouse,i.owner,i.supply_cents,i.cost_cents,
                b.owner_id,b.warehouse_id,b.sku_id,b.quantity_id,b.unit_name
            FROM tr_items i JOIN tr_groups g ON i.group_code=g.code JOIN tr_windows w ON g.code=w.group_code
            LEFT JOIN tr_item_jackyun b ON b.group_code=i.group_code AND b.sku=i.sku
            WHERE w.ends_at>=? AND w.starts_at<=? ORDER BY g.code""", (min(stamps),max(stamps))):
        if (row['client'],row['brand']) not in parties:
            continue
        if row['owner_id'] is None:
            index[row['client'],row['brand'],row['sku']].append((row,None,''))
            by_name[row['client'],row['brand'],row['item_name']].append(row)
        else:
            bound.append(row)
    if bound:
        for item,stock,reason in _bound_items(db,bound):
            party = (item['client'],item['brand'])
            if not stock or not stock['goodsNo']:
                # A lost binding can mask an overlap. Never silently fall back to
                # a different owner, warehouse or unbound plan in the same window.
                unresolved[party].append((item,reason))
                continue
            for key in {stock['goodsNo'],item['sku']}:
                index[(*party,key)].append((item,stock,reason))
    for line,stamp in zip(lines,stamps):
        party=(line['client'],line['brand'])
        matches=[]
        issue=next((reason for m,reason in unresolved[party] if m['starts_at']<=stamp<=m['ends_at']),'')
        for m,stock,reason in index[(*party,line['sku'])]:
            if not m['starts_at']<=stamp<=m['ends_at']:
                continue
            if stock:
                # A raw goodsNo is not a barcode, even when the strings coincide.
                # An explicitly corrected SKU can instead identify the bound item.
                if line['sku']!=stock['goodsNo'] and line['sku']==line['source']['sku']:
                    continue
                if reason or line['source']['goods_name']!=stock['goodsName']:
                    issue=reason or '销售与库存品名不符，未归团'
                    continue
            elif m['item_name'] != line['source']['goods_name']:
                issue = '销售与团商品品名不符，未归团'
                continue
            matches.append(m)
        selected = assigned.get(line['source']['line_id'])
        choices = []
        if (len(lines)==1 or selected) and not line.get('hold'):
            # A naming alias is eligible for manual review only on an unbound group.
            # Never use it to override a changed Jackyun barcode or inventory identity.
            aliases = [m for m in by_name[(*party,line['source']['goods_name'])]
                       if not issue and line['source']['goods_name'] and m['sku']!=line['sku']
                       and m['starts_at']<=stamp<=m['ends_at']]
            for m in matches+aliases:
                signature = [dict(m),line['source'],line['sku'],line['sale'],line['supply']]
                choices.append(dict(code=m['code'],name=m['name'],sku=m['sku'],warehouse=m['warehouse'],
                                  owner=m['owner'],starts_at=m['starts_at'],ends_at=m['ends_at'],
                                  alias=m in aliases,token=sales_proofs.digest(signature),
                                  price_diff=(line['sale'],line['supply']) != (m['supply_cents'],m['cost_cents'])))
            if len(lines)==1:
                line['group_choices'] = choices
        match = dict(status='无匹配团次')
        if line.get('hold'):
            match['status'] = '原单待复核'
        elif selected:
            prior = json.loads(selected['proposal'])
            candidate = next((m for m in choices if m['token']==prior['token']),None)
            if selected['state']=='pending':
                match['status'] = '人工归团待复核'
            elif not candidate:
                match['status'] = '人工归团依据已变化，请重新核对'
            else:
                match = dict(candidate,status='人工归团已核准',manual=True)
        elif issue:
            match['status'] = issue
        elif len(matches)>1:
            match['status'] = '档期冲突，未归团'
        elif matches:
            m=matches[0]
            match.update(status='匹配当前排期',code=m['code'],name=m['name'],
                         warehouse=m['warehouse'],owner=m['owner'],
                         price_diff=(line['sale'],line['supply']) != (m['supply_cents'],m['cost_cents']))
        line['group_match'] = match


def _source_stamp():
    path = os.getenv('ERP_JKY_ORDERS_FILE')
    if path:
        try:
            stat = os.stat(path)
            return stat.st_dev, stat.st_ino, stat.st_mtime_ns, stat.st_size
        except OSError:
            return None


def _matched_lines(db, group, rights):
    # A group can span many statement batches. Read one ordered cursor, keep only
    # its exact parties, and apply the same live-order checks as the statement.
    import sales_desk as desk
    stamp = _source_stamp()
    records = db.execute(f'SELECT payload FROM ({sales_adjustments.effective_sql()}) WHERE day BETWEEN ? AND ? ORDER BY day DESC,line_id',
                         (group['starts_on'], group['ends_on']))
    while batch := records.fetchmany(1000):
        lines = [r for r in (json.loads(b[0]) for b in batch)
                 if r['client']==group['client'] and r['brand']==group['brand']]
        if not lines:
            continue
        states,_,_ = desk._statuses(db,lines,rights)
        for line in lines:
            line['hold'] = states[line['source']['line_id']]['hold']
        attach(db,lines)
        sales_proofs.counts(db,lines)
        for line in lines:
            if line['group_match'].get('code')==group['code']:
                line.update(desk._totals(line))
                yield line
    if stamp!=_source_stamp():
        raise ValueError('销售快照已更新，请重新核对团次')


def report(db, who, data):
    import sales_desk as desk
    rights=desk._rights(who)
    if not rights['edit']:
        raise PermissionError()
    code=desk._text(data,'group','团号')
    group=db.execute('SELECT * FROM tr_groups WHERE code=?',(code,)).fetchone()
    if not group:
        raise ValueError('团次已变化，请刷新排期')
    rows=[]
    for r in _matched_lines(db, group, rights):
        match=r['group_match']
        raw=r['source']
        rows.append(dict(line_id=raw['line_id'],order_no=raw['order_no'],sku=r['sku'],qty=raw['qty'],
                         net=r['net'],refund=r['refund'],pending=r['pending'],in_qty=r['in_qty'],
                         out_qty=r['out_qty'],price_diff=match['price_diff'],
                         manual=bool(match.get('manual')),expected_return=r['expected_return'],
                         verified_return=r['verified_return'],unverified_return=r['unverified_return'],
                         intercepted=r['intercepted'],receivable=bool(r.get('receivable'))))
    return dict(code=code, rows=rows, orders=len({r['order_no'] for r in rows}),
                net=sum(r['net'] for r in rows), refund=sum(r['refund'] for r in rows),
                pending=sum(r['pending'] for r in rows),in_qty=sum(r['in_qty'] for r in rows),
                out_qty=sum(r['out_qty'] for r in rows),
                **{key:sum(r[key] for r in rows) for key in ('expected_return','verified_return','unverified_return','intercepted')})
