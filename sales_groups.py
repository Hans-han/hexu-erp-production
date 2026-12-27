"""Finance-only cross-page pricing. Rebuild the selection on the server before posting."""
from collections import defaultdict
import hashlib
import json
import os

import invoice_aliases
import invoice_need
import order_snapshot
import sales_batch
import sales_pricing
import sales_review

FILTERS = ('q', 'until', 'client')
ACTIONS = {'group_price': {*FILTERS, 'group', 'confirmed', 'supply', 'note', 'exclude'}}
LIMIT = 20000
CHUNK = 280   # each inference query uses at most three SQLite placeholders per row


def _window(path):
    try:
        info = os.stat(path, follow_symlinks=False)
    except (OSError, TypeError):
        raise ValueError('销售快照暂不可用，请先核对同步状态') from None
    return info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns, info.st_ctime_ns


def _source_stamp(path):
    stock = os.getenv('ERP_JKY_INVENTORY_FILE')
    return _window(path), _window(stock) if stock and os.path.isfile(stock) else None


def _unchanged(path, stamp):
    if _source_stamp(path) != stamp:
        raise ValueError('处理期间吉客云快照已更新，本组未保存，请重新核对')


def _digest(value):
    import sales_desk as desk
    return hashlib.sha256(desk._json(value).encode()).hexdigest()


def _supplier_history(db):
    # History is only a reason to ask for verification. Never use it as purchase evidence.
    profiles = defaultdict(set)
    for context, supplier in db.execute('SELECT context,supplier FROM sd_name_rules WHERE active=1'):
        profiles[context].add(supplier)
    imported = defaultdict(set)
    for supplier, encoded in db.execute("""SELECT scope,product FROM invoice_name_log
            WHERE id IN (SELECT MAX(id) FROM invoice_name_log GROUP BY scope,source_key)
            AND product IS NOT NULL AND scope<>''"""):
        product = json.loads(encoded)
        for code in (product['sku'], product.get('code'), product.get('barcode'), product['sku'].split(':')[-1]):
            if code:
                imported[code].add(supplier)
    return profiles, imported


def _scan(db, data):
    """One complete query, no page traversal. Every commit rechecks filter and source."""
    scope = {k:data.get(k,None if k=='until' else '') for k in FILTERS}
    path = os.getenv('ERP_JKY_ORDERS_FILE')
    stamp = _source_stamp(path)
    page = order_snapshot.page(path, **scope, ledger=db, pricing='pending', limit=LIMIT)
    if page['state'] != 'ready':
        raise ValueError('请先确认吉客云销售快照已同步且未超过 24 小时')
    if page['total'] != len(page['rows']):
        raise ValueError('符合条件的待核价明细超过 20,000 行，请先筛选客户或商品')
    cutoff = db.execute('SELECT closed_through FROM fin_control WHERE id=1').fetchone()
    # Build one index per request. Recompute at submit, including newly published stock.
    checks = sales_review.Evidence() if page['rows'] else None
    scan = sales_batch.ReferenceScan()
    profiles, imported = _supplier_history(db)
    groups, blocked, cost_errors = {}, [], {}
    evidence = []
    for start in range(0, page['total'], CHUNK):
        rows = [{k:r[k] for k in order_snapshot.COLUMNS} for r in page['rows'][start:start+CHUNK]]
        matches = sales_batch._matches(db, rows, shops=scan.shops,scan=scan)
        hints = sales_batch._suggestions(db, rows, matches, scan.shops, cutoff, evidence=checks)
        live = matches[4]
        for row in rows:
            key = row['line_id']
            hint = hints.get(key)
            if not hint:
                raise ValueError('待核价范围已变化，请重新核对')
            _, product, draft = checks.details[key]
            context = invoice_aliases.context({**hint, 'source':row})
            supplier = draft.get('supplier','')
            if supplier:
                profiles[context].add(supplier)
            reason = hint['batch_block'] or '、'.join(hint['conflicts'])
            if not reason and hint['missing'] and hint['missing'] != ['供货价']:
                reason = '待补'+'、'.join(hint['missing'])
            if not reason:
                dims = hint['client'], hint['brand'], hint['platform'], ''
                if dims not in cost_errors:
                    try:
                        sales_pricing._cost_rule(db, dims)
                    except ValueError as exc:
                        cost_errors[dims] = str(exc)
                    else:
                        cost_errors[dims] = ''
                reason = cost_errors[dims]
            order = {k:row[k] for k in ('line_id','order_no','web_order_no','qty')}
            evidence.append((hint['signature'], draft, reason, product))
            if reason:
                blocked.append(dict(order, reason=reason, sku=row['sku'], goods_name=row['goods_name']))
                continue
            # Don't let a shared SKU erase the contract day, seller, shop, physical
            # packaging, supplier draft or the basis from which the price was inferred.
            fields = {k:hint[k] for k in ('client','brand','platform','sku','sale','supply','sources')}
            fields.update(day=row['ordered_at'][:10], goods_name=row['goods_name'], spec=row['spec'],
                          barcode=row['barcode'], supplier=supplier, incoming=draft.get('incoming',''),
                          seller=row['source_salesperson'], status=row['status'],
                          unit=row['unit'], trade_unit=row['trade_unit'], platform_code=row['platform_code'])
            axis = _digest([fields, row['source_shop_key'], row['source_sale_unit_cents'], row['gift']])
            if axis not in groups:
                groups[axis] = dict(fields, context=context, orders=[], originals=[], qty=0)
            group = groups[axis]
            group['qty'] += row['qty']
            group['orders'].append(order)
            group['originals'].append((live[key],draft))
    _unchanged(path, stamp)
    signature = _digest([scope, page['observed_at'], evidence])
    available = []
    for axis, group in groups.items():
        known = profiles[group.pop('context')] | imported[group['sku']] | imported[group['barcode']]
        if len(known) > 1 and not group['supplier']:
            blocked.extend(dict(order, reason='同一商品有多个供方，请先核对进项', sku=group['sku'],
                                goods_name=group['goods_name']) for order in group['orders'])
            continue
        group['group'] = _digest([axis, signature, [o['line_id'] for o in group['orders']]])
        available.append(group)
    return dict(total=page['total'], groups=available, blocked=blocked, observed_at=page['observed_at']), path, stamp


def preview(db, data):
    if data.keys() - {'view', *FILTERS}:
        raise ValueError('跨页分组只支持客户、下单截至日和关键词筛选')
    report, _, _ = _scan(db, data)
    for group in report['groups']:
        group.pop('originals')
    return report


def _prepare(db, data, rights, who, group):
    import sales_desk as desk
    exclude = data.get('exclude', [])
    members = {o['line_id'] for o in group['orders']}
    if (not isinstance(exclude, list) or not all(isinstance(i,str) for i in exclude)
            or len(set(exclude)) != len(exclude) or not set(exclude) < members):
        raise ValueError('排除的商品行无效，请重新核对')
    members.difference_update(exclude)
    manual = group['supply'] is None
    supply = desk._num(data, 'supply', '供货单价', 1)
    if not manual and supply != group['supply']:
        raise ValueError('匹配价不能在跨页分组中修改，请单独核对')
    note = desk._text(data, 'note', '补价依据', manual, 200)
    lines = []
    for item, draft in group['originals']:
        row = item['row']
        if row['line_id'] not in members:
            continue
        problems = sales_review.draft_issues(row,draft,supply)
        if problems:
            raise ValueError('、'.join(problems)+'，请单独核对')
        body = {k:group[k] for k in ('client','sku','brand','platform','sale')}
        body.update(line_id=row['line_id'], signature=item['signature'], supply=supply, note=note,
                    confirm_variance=False)
        terms = invoice_need.agreement(db, row)
        if terms:
            body['distribution_token'] = terms['token']
        line = desk._save_line(db, body, None, rights, actor=who['name'], batch_source=item)
        if manual:
            if line['price_source'] != '单行手填':
                raise ValueError('适用价已变化，请重新核对')
            line['price_source'] = '批量手填'
        elif line['price_source'] == '单行手填':
            raise ValueError('未能确认适用价格，请单独核对')
        lines.append(line)
    return lines


def submit(db, data, rights, who, version):
    import sales_desk as desk
    if not rights['finance']:
        desk._denied()
    if data.get('confirmed') is not True or not isinstance(data.get('group'), str):
        raise ValueError('请确认本组全部商品的供货、归属和销售价格')
    db.execute('SAVEPOINT group_price')
    try:
        report, path, stamp = _scan(db, data)
        group = next((g for g in report['groups'] if g['group'] == data['group']), None)
        if not group:
            raise ValueError('订单范围、价格或依据已变化，本组未保存，请重新核对')
        lines = _prepare(db, data, rights, who, group)
        journal = {k:v for k,v in data.items() if k != '_actor'}
        journal.update(sources=group['sources'], sale=group['sale'], supplier=group['supplier'],
                       ids=[line['source']['line_id'] for line in lines])
        change = db.execute("""INSERT INTO sd_changes(actor,action,payload)
            SELECT ?,?,? WHERE ?=(SELECT COALESCE(MAX(id),0) FROM sd_changes)""",
            (who['name'], data['action'], desk._json(journal), version))
        if change.rowcount != 1:
            raise ValueError('版本已变化，请重新核对')
        sales_batch.store_prices(db, lines)
        _unchanged(path, stamp)
    except Exception:
        db.execute('ROLLBACK TO group_price')
        raise
    finally:
        db.execute('RELEASE group_price')
    return dict(ok=True, version=change.lastrowid, count=len(lines))
