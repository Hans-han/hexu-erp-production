"""Finance review of unregistered sales lines. No payment, invoice or stock posting."""
from collections import defaultdict
import hashlib
import json
import os

import order_snapshot
import invoice_need
import sales_pricing
import sales_review

ACTIONS = {'batch_sheet': {'rows','confirmed','note','confirm_variance','business_type'},
           'batch_price': {'rows','confirmed','note','confirm_variance','business_type'},
           'batch_assign': {'rows','confirmed','note'},
           'batch_unassign': {'line_id','confirmed','note'}}
ROW_KEYS = {'line_id', 'signature', 'client', 'brand', 'platform', 'supply', 'sale'}


def init(db):
    # Searchable projection of confirmed dimensions only. Changing an ERP assignment
    # replaces that line's evidence; previous financial history stays in sd_changes.
    db.executescript("""
        CREATE TABLE IF NOT EXISTS sd_reviewed_assignments(
            line_id TEXT PRIMARY KEY, source_hash TEXT NOT NULL, order_no TEXT NOT NULL,
            ordered_at TEXT NOT NULL, sku TEXT NOT NULL, goods_name TEXT NOT NULL,
            client TEXT NOT NULL, brand TEXT NOT NULL, platform TEXT NOT NULL,
            actor TEXT NOT NULL, day TEXT NOT NULL, evidence TEXT NOT NULL);
        CREATE INDEX IF NOT EXISTS sd_reviewed_order ON sd_reviewed_assignments(order_no,ordered_at);
        CREATE INDEX IF NOT EXISTS sd_reviewed_sku ON sd_reviewed_assignments(sku,goods_name);
        CREATE TABLE IF NOT EXISTS sd_assignment(
            line_id TEXT PRIMARY KEY REFERENCES sd_lines(line_id),
            order_no TEXT NOT NULL, ordered_at TEXT NOT NULL, sku TEXT NOT NULL,
            goods_name TEXT NOT NULL, client TEXT NOT NULL, brand TEXT NOT NULL, platform TEXT NOT NULL,
            shop_key TEXT NOT NULL DEFAULT '');
        CREATE INDEX IF NOT EXISTS sd_assignment_order ON sd_assignment(order_no,ordered_at);
        CREATE INDEX IF NOT EXISTS sd_assignment_product ON sd_assignment(sku,goods_name);
    """)
    if 'shop_key' not in {r[1] for r in db.execute('PRAGMA table_info(sd_assignment)')}:
        db.execute("ALTER TABLE sd_assignment ADD COLUMN shop_key TEXT NOT NULL DEFAULT ''")
    db.execute('CREATE INDEX IF NOT EXISTS sd_assignment_shop ON sd_assignment(shop_key)')
    for rec in db.execute("""SELECT s.payload FROM sd_lines s LEFT JOIN sd_assignment a
                            ON s.line_id=a.line_id WHERE a.line_id IS NULL"""):
        remember(db, json.loads(rec[0]))


def remember(db, line):
    row = line['source']
    db.execute('DELETE FROM sd_reviewed_assignments WHERE line_id=?',(row['line_id'],))
    db.execute("""INSERT INTO sd_assignment
        (line_id,order_no,ordered_at,sku,goods_name,client,brand,platform,shop_key)
        VALUES(?,?,?,?,?,?,?,?,?)
        ON CONFLICT(line_id) DO UPDATE SET sku=excluded.sku, client=excluded.client,
            brand=excluded.brand, platform=excluded.platform, shop_key=excluded.shop_key""",
        (row['line_id'], row['order_no'], row['ordered_at'], line['sku'], row['goods_name'],
         line['client'], line['brand'], line['platform'], row.get('source_shop_key','')))


def customer_key(row):
    """One ERP order can contain lines from different web orders."""
    return row['order_no'],row.get('web_order_no',''),row['ordered_at'],shop_key(row)


def shop_key(row):
    return row.get('source_shop_key',''),row.get('platform_code','')


class ReferenceScan:
    """Share verified references across chunks of one immutable snapshot, never across requests."""
    def __init__(self, src=None, fields=None):
        self.src, self.fields = src, fields
        self.orders, self.skus, self.shop_keys = set(), set(), set()
        self.customers, self.brands, self.shops = defaultdict(set), defaultdict(set), defaultdict(set)

    def live(self, rows, supporting_ids):
        # The exception filter already has the selected rows on the original read-only
        # connection. A rotated path must not mix a second set of support rows into it.
        def item(row):
            return dict(row=row,stale=False,signature=order_snapshot.source_signature(row))
        result = {row['line_id']:item(row) for row in rows}
        keys = list(supporting_ids-result.keys())
        for start in range(0,len(keys),500):
            group = keys[start:start+500]
            marks = ','.join('?' for _ in group)
            for record in self.src.execute(f'SELECT {self.fields} FROM lines WHERE line_id IN ({marks})',group):
                row = order_snapshot._checked_row(dict(record))
                result[row['line_id']] = item(row)
        return result


def _matches(db, rows, *, shops=None, scan=None):
    """Never guess a customer from the SKU, selling price, or number of matching price lists."""
    orders = list({r['order_no'] for r in rows})
    skus = list({r['sku'] for r in rows})
    keys = list({r['line_id'] for r in rows})
    def slots(vals):
        return ','.join('?' for _ in vals)
    customers, brands = defaultdict(set), defaultdict(set)
    existing = {}
    import sales_desk as desk
    # The assignment index is a candidate list, not authority. Compare both the
    # selection and its supporting lines against the same immutable snapshot.
    # An explicit platform is sufficient. Do not load every order in a large shop
    # just to check a fallback that cannot be used.
    shop_keys = set()
    if shops is not None:
        shop_keys = {r['source_shop_key'] for r in rows if r.get('source_shop_key') and not r.get('source_platform')}
    candidate_skus = skus
    if scan is not None:
        customers, brands = scan.customers, scan.brands
        orders = list(set(orders)-scan.orders)
        candidate_skus = list(set(skus)-scan.skus)
        shop_keys = shop_keys-scan.shop_keys
        scan.orders.update(orders)
        scan.skus.update(candidate_skus)
        scan.shop_keys.update(shop_keys)
    by_shop = f' OR shop_key IN ({slots(shop_keys)})' if shop_keys else ''
    candidates = [r[0] for r in db.execute(f"""SELECT line_id FROM sd_assignment
                   WHERE order_no IN ({slots(orders)}) OR sku IN ({slots(candidate_skus)}){by_shop}""",
                   [*orders,*candidate_skus,*shop_keys])]
    reviewed = {r['line_id']:dict(r) for r in db.execute(f"""SELECT * FROM sd_reviewed_assignments
                WHERE order_no IN ({slots(orders)}) OR sku IN ({slots(candidate_skus)}) OR line_id IN ({slots(keys)})""",
                orders+candidate_skus+keys)}
    support = set(candidates) | reviewed.keys()
    live = (scan.live(rows,support) if scan is not None and scan.src is not None
            else desk._sources(list(support | set(keys))))
    for key, entry in reviewed.items():
        current = live.get(key)
        if (not current or current['stale']
                or not order_snapshot.assignment_matches(current['row'], entry['source_hash'])):
            entry['changed'] = True
            continue
        customers[customer_key(current['row'])].add((entry['client'],entry['platform']))
        brands[entry['sku'],entry['goods_name']].add(entry['brand'])
    if any(r['line_id'] not in live or live[r['line_id']]['row'] != r for r in rows):
        raise ValueError('销售快照有变化，请刷新后再核对')
    candidates = [key for key in candidates if key in live]
    for start in range(0, len(candidates), 500):
        batch = candidates[start:start+500]
        for key, payload in db.execute(f"SELECT line_id,payload FROM sd_lines WHERE line_id IN ({slots(batch)})", batch):
            saved = json.loads(payload)
            original = saved['source']
            if desk._hold(saved, live[key]) or original['status'] in desk.VOID or original['gift'] == 1:
                continue
            customers[customer_key(live[key]['row'])].add((saved['client'],saved['platform']))
            brands[(saved['sku'],original['goods_name'])].add(saved['brand'])
            if original.get('source_shop_key') in shop_keys:
                shops[shop_key(original)].add(saved['platform'])
    if db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='product_library'").fetchone():
        for sku, name, brand in db.execute(f"SELECT sku,name,brand FROM product_library WHERE sku IN ({slots(skus)})", skus):
            if brand.strip():
                brands[(sku,name)].add(brand)
    for key, payload in db.execute(f"SELECT line_id,payload FROM sd_lines WHERE line_id IN ({slots(keys)})", keys):
        line = json.loads(payload)
        existing[key] = {k:line[k] for k in ('client','platform','brand','supply','sale','sku')}
    plans = [dict(r) for r in db.execute(f"""SELECT client,sku,starts,ends,supply,sale FROM sd_rules
                                           WHERE sku IN ({slots(skus)}) ORDER BY starts DESC,client""", skus)]
    return customers, brands, existing, plans, {k:live[k] for k in keys}, reviewed


def _reference_issues(row, pairs, names, assignment):
    """Do not silently replace an explicit source value with another line's evidence."""
    clients = {p[0] for p in pairs}
    platforms = {p[1] for p in pairs}
    for key, label, values, basis in (
            ('client','客户',clients,'同单'),
            ('platform','平台',platforms,'同单'),
            ('brand','品牌',names,'同货号和品名')):
        source = row.get('source_'+key)
        if assignment and source and assignment[key]!=source:
            yield f'吉客云{label}「{source}」与本行已确认值「{assignment[key]}」不一致'
        elif len(values)>1:
            text = '、'.join(sorted(values)[:3]) + ('等' if len(values)>3 else '')
            original = f'吉客云{label}「{source}」，' if source else ''
            yield f'{original}{basis}有多个{label}「{text}」'
        elif source and values and source not in values:
            yield f'吉客云{label}「{source}」与{basis}{label}「{next(iter(values))}」不一致'


def _dimensions(row, pairs, names, assignment, platforms):
    """Keep the order's reviewed owner ahead of read-only hints. Never infer a client from a shop."""
    result = dict(client='', brand='', platform='', sku=row['sku'], supply=None, sale=None,
                  sources={}, conflicts=[], missing=[])
    sources, conflicts = result['sources'], result['conflicts']
    if row['sku']:
        sources['sku'] = '吉客云货号'
    if not row['goods_name']:
        conflicts.append('吉客云原单缺商品名，请单独核对')
    if assignment and assignment.get('changed'):
        conflicts.append('原单已变，请撤销旧归属后重新核对')
        assignment = None
    conflicts.extend(_reference_issues(row,pairs,names,assignment))
    client, platform = next(iter(pairs)) if len(pairs)==1 else ('','')
    # Never combine the other customer's price or platform with this order.
    if ((row.get('source_client') and row['source_client']!=client)
            or (row.get('source_platform') and row['source_platform']!=platform)):
        client, platform = '', ''
    brand = next(iter(names)) if len(names)==1 and row['sku'] and row['goods_name'] else ''
    for key, matched, basis in (
            ('client',client,'同单已核对'),
            ('brand',brand,'货号与品名匹配'),
            ('platform',platform,'同单已核对')):
        source = row.get('source_'+key, '')
        if assignment:
            result[key], sources[key] = assignment[key], '本行已确认'
        elif source:
            result[key], sources[key] = source, '吉客云原单'
        elif matched:
            result[key], sources[key] = matched, basis
    if not result['platform'] and not pairs:
        if len(platforms)==1:
            result['platform'], sources['platform'] = next(iter(platforms)), '同店已核价'
        elif len(platforms)>1:
            conflicts.append('同一店铺对应多个平台')
    return result


def _suggestions(db, rows, matches, shops, cutoff, *, evidence=None):
    clients, brands, existing, plans, live, reviewed = matches
    output = {}
    for row in rows:
        key = row['line_id']
        if key in existing or _unavailable(row, live[key]['stale'], cutoff):
            continue
        pairs, names = clients[customer_key(row)], brands[(row['sku'],row['goods_name'])]
        hint = _dimensions(row,pairs,names,reviewed.get(key),shops.get(shop_key(row),set()))
        hint['batch_block'] = (_block(row,False,cutoff) or _assignment_block(row,reviewed.get(key),pairs,names)
                               or sales_pricing.source_issue(row))
        terms = invoice_need.agreement(db, row)
        hint['batch_block'] = hint['batch_block'] or invoice_need.agreement_block(terms)
        hint['signature'] = invoice_need.signed(_signature(row,clients,brands,shops), terms)
        output[key] = hint
    if output:
        evidence = evidence or sales_review.Evidence()
        evidence.fill(db, live, output, plans)
        sales_pricing.fill_suggestions(db, plans, live, output)
        evidence.check(live, output)
    return output


def suggestions(db, rows, *, evidence=None, scan=None):
    """Finance only. Reuse batch evidence for both the list and the single-line editor."""
    cutoff = db.execute('SELECT closed_through FROM fin_control WHERE id=1').fetchone()
    source = [{k:r[k] for k in order_snapshot.COLUMNS} for r in rows
              if r.get('client_source')!='priced' and not _unavailable(r,False,cutoff)]
    if not source:
        return {}
    shops = scan.shops if scan is not None else defaultdict(set)
    matches = _matches(db,source,shops=shops,scan=scan)
    return _suggestions(db,source,matches,shops,cutoff,evidence=evidence)


def _signature(row, clients, brands, shops):
    import sales_desk as desk
    pairs = clients[customer_key(row)]
    names = brands[(row['sku'],row['goods_name'])]
    platforms = shops.get(shop_key(row),()) if not pairs and not row.get('source_platform') else ()
    source = order_snapshot.prefill_signature(row)
    if not pairs and not names and not platforms:
        return source
    evidence = [source, sorted(pairs), sorted(names), sorted(platforms)]
    return hashlib.sha256(desk._json(evidence).encode()).hexdigest()


def _unavailable(row, stale, cutoff):
    import sales_desk as desk
    if stale:
        return '同步已超过 24 小时'
    if row['status'] in desk.VOID or row['status'] == '4121':
        return '已取消或取消中'
    if not cutoff or row['ordered_at'][:10] <= cutoff[0]:
        return '已关账'
    if row['gift'] == 1:
        return '赠品，需单独核对'
    return ''


def _block(row, stale, cutoff):
    # Missing product identity stops a batch, but the single-line editor can
    # still prefill the other known fields and let finance correct the SKU.
    return _unavailable(row,stale,cutoff) or (
        '缺货号或品名，需单独核对' if not row['sku'] or not row['goods_name'] else '')


def _assignment_block(row,assignment,pairs,names):
    if assignment and assignment.get('changed'):
        return '原单已变，请撤销已确认的归属后重新核对'
    if len(pairs)>1 or len(names)>1:
        return '归属冲突，需单独核对'
    if not assignment:
        issue = next(_reference_issues(row,pairs,names,None),None)
        if issue:
            return '归属冲突，'+issue+'，需单独核对'
    return ''


def price_block(row, item, assignment):
    """An override of a source dimension requires a separate assignment or a single review."""
    for key, label in (('client','客户'), ('brand','品牌'), ('platform','平台')):
        actual = assignment[key] if assignment else row.get('source_'+key)
        if actual and item.get(key)!=actual:
            return label+'与已确认归属或吉客云原单冲突，请单独核对'
    return sales_pricing.source_issue(row)


def raw_issues(db, rows):
    """Only show unpriced source omissions. Never consult contract, supplier or cost data."""
    if not rows:
        return {}
    cutoff = db.execute('SELECT closed_through FROM fin_control WHERE id=1').fetchone()
    keys = [r['line_id'] for r in rows]
    marks = ','.join('?' for _ in keys)
    booked = {r[0] for r in db.execute(f'SELECT line_id FROM sd_lines WHERE line_id IN ({marks})', keys)}
    verified = dict(db.execute(f'SELECT line_id,source_hash FROM sd_reviewed_assignments WHERE line_id IN ({marks})',
                               keys))
    result = {}
    for row in rows:
        key = row['line_id']
        if key in booked or _unavailable(row,False,cutoff):
            continue
        issues = sales_pricing.source_issues(row)
        fields = [('sku','货号'), ('goods_name','商品名')]
        if key not in verified or not order_snapshot.assignment_matches(row, verified[key]):
            fields.extend([('source_client','下游客户'), ('source_brand','品牌'), ('source_platform','销售平台')])
        missing = [label for name,label in fields if not row.get(name)]
        if missing:
            issues.append('原单缺少'+'、'.join(missing))
        if row['sale_cents'] is None:
            issues.append('原单商品销售金额缺失')
        elif row['sale_cents'] == 0:
            issues.append('原单商品销售金额为零')
        elif row.get('source_sale_unit_cents') is None and row['sale_cents'] % row['qty']:
            issues.append('原单销售金额无法按件均分到分')
        if issues:
            result[key] = issues
    return result


def pending_keys(ledger,src,version,clauses,args,stale,*,pricing='pending'):
    """Filter the entire snapshot before deriving customer choices or a page."""
    import sales_desk as desk
    cutoff=ledger.execute('SELECT closed_through FROM fin_control WHERE id=1').fetchone()
    if stale or not cutoff:
        return
    excluded=(*desk.VOID,'4121')
    terms=[*clauses,'ordered_at>?','status NOT IN ('+','.join('?' for _ in excluded)+')']
    if pricing == 'pending':
        terms.extend(("sku<>''","goods_name<>''"))
    if version!=order_snapshot.LEGACY_FORMAT:
        terms.append('gift IS NOT 1')
    fields = 'line_id' if pricing == 'pending' else order_snapshot.line_columns(version)
    cursor=src.execute('SELECT '+fields+' FROM lines WHERE '+' AND '.join(terms),
                       (*args,cutoff[0]+' 23:59:59',*excluded))
    evidence = sales_review.Evidence() if pricing=='review' else None
    scan = ReferenceScan(src,fields) if pricing=='review' else None
    # A known SKU absent from both sources cannot receive a supply price.
    # Still inspect missing SKUs (inventory can resolve them) and every SKU
    # with a possible price through the normal customer/date/contract logic.
    priced_skus=None
    if pricing=='review':
        known=ledger.execute('SELECT sku FROM sd_rules UNION SELECT sku FROM sd_contract_prices LIMIT 50001').fetchall()
        if len(known)<=50000:
            priced_skus={r[0] for r in known}
    # Already priced IDs stay excluded even after the live source has changed.
    while True:
        batch=cursor.fetchmany(280)
        if not batch:
            return
        if pricing == 'source_review':
            for key in raw_issues(ledger,[order_snapshot._checked_row(dict(row)) for row in batch]):
                yield (key,)
            continue
        marks=','.join('?' for _ in batch)
        booked={r[0] for r in ledger.execute(f'SELECT line_id FROM sd_lines WHERE line_id IN ({marks})',
                                           [r['line_id'] for r in batch])}
        rows = [row for row in batch if row['line_id'] not in booked]
        if pricing == 'review':
            checked=[order_snapshot._checked_row(dict(row)) for row in rows]
            needs_supply={r['line_id'] for r in checked
                          if priced_skus is not None and r['sku'] and r['sku'] not in priced_skus}
            hints=suggestions(ledger,[r for r in checked if r['line_id'] not in needs_supply],
                              evidence=evidence,scan=scan)
            for row in checked:
                key=row['line_id']
                if key in needs_supply or (key in hints and hints[key]['review_issues']):
                    yield (key,)
        else:
            for row in rows:
                yield (row['line_id'],)


def _ids(raw):
    import sales_desk as desk
    keys = json.loads(raw) if isinstance(raw,str) and len(raw) <= 4096 else []
    if (not isinstance(keys,list) or not 1 <= len(keys) <= order_snapshot.PAGE_SIZE
            or not all(isinstance(k,str) for k in keys) or len(set(keys)) != len(keys)):
        raise ValueError('请从订单明细重新选择待核价行')
    return [desk._id({'line_id':key}) for key in keys]


def _snapshot(db, data):
    if 'recheck_ids' in data:
        # A successful assignment can move the line out of "未归属" or onto a
        # different page. Read back exactly the submitted IDs, never replacement rows.
        import sales_desk as desk
        if set(data) - {'view','recheck_ids'} or data.get('view')!='batch':
            raise ValueError('回查商品行不能混用其他筛选条件')
        keys = _ids(data['recheck_ids'])
        window = {}
        live = desk._sources(keys,window=window)
        if len(live)!=len(keys):
            raise ValueError('原单范围已变化，请返回订单明细刷新后重新核对')
        return dict(state='stale' if window['stale'] else 'ready', rows=[live[k]['row'] for k in keys],
                    total=len(keys), offset=0, limit=order_snapshot.PAGE_SIZE, next_offset=None,
                    start=window['start'],end=window['end'],observed_at=window['observed_at'])
    page = order_snapshot.page(os.getenv('ERP_JKY_ORDERS_FILE'), q=data.get('q',''), offset=data.get('offset',0),
                               until=data.get('until'), client=data.get('client',''), ledger=db, pricing=data.get('pricing',''))
    # Customer filters are presentation data, never part of the signed source row.
    for row in page['rows']:
        row.pop('client')
        row.pop('client_source')
    if 'ids' in data:
        # Only the visible, unpriced lines on the original page. A changed
        # snapshot must never silently replace them with other orders.
        keys = _ids(data['ids'])
        rows = [r for r in page['rows'] if r['line_id'] in keys]
        if len(rows) != len(keys):
            raise ValueError('原单范围已变化，请返回订单明细刷新后重新核对')
        page.update(rows=rows, offset=0, next_offset=None, total=len(rows))
    return page


def read(db, data, *, summary_only=False, admin=False):
    page = _snapshot(db, data)
    rows = page['rows']
    if not rows:
        return dict(snapshot=page, plans=[], platforms=[])
    shops = defaultdict(set)
    matches = _matches(db, rows, shops=shops)
    clients, brands, existing, plans, live, reviewed = matches
    cutoff = db.execute('SELECT closed_through FROM fin_control WHERE id=1').fetchone()
    hints = _suggestions(db,rows,matches,shops,cutoff)
    import source_calibration
    import jky_goods_brand
    raw_calibration = source_calibration.report_rows() if source_calibration.enabled() and not summary_only else None
    catalog=jky_goods_brand.cache() if raw_calibration is not None else {}
    for row in rows:
        terms = invoice_need.agreement(db, row)
        signature = invoice_need.signed(_signature(row,clients,brands,shops), terms)
        pairs = clients[customer_key(row)]
        names = brands[(row['sku'],row['goods_name'])]
        saved = existing.get(row['line_id'])
        block = '已核价' if saved else _block(row, page['state'] != 'ready', cutoff)
        assignment=reviewed.get(row['line_id'])
        if assignment:
            # Keep the API's original digest format for post-save verification.
            assignment = dict(assignment, source_hash=assignment['source_hash'].partition(':')[0])
        block = block or _assignment_block(row,assignment,pairs,names) or sales_pricing.source_issue(row) or invoice_need.agreement_block(terms)
        client, platform = next(iter(pairs)) if len(pairs) == 1 else ('','')
        brand = next(iter(names)) if len(names)==1 else ''
        row.update(signature=signature, source_signature=live[row['line_id']]['signature'],
                   block=block, registered=saved, assignment=assignment, platform=platform,
                   client=client or row['source_client'], brand=brand or row['source_brand'],
                   source_prefill=bool(not client and row['source_client']))
        hint = hints.get(row['line_id'])
        if hint:
            row.update(suggestion=hint, client=hint['client'], brand=hint['brand'], platform=hint['platform'],
                       block=hint['batch_block'])
        if raw_calibration is not None:
            evidence = source_calibration.project(db,row,admin=admin,evidence=raw_calibration,catalog=catalog)
            row['calibration'] = {k:evidence[k] for k in ('brand_status','supplier_status')}
            if evidence['cost_visible']:
                row['calibration']['cost_status'] = evidence['cost_state']
            row['supplier_code'] = evidence['supplier_code']
            if evidence['brand'] and not row['brand']:
                row['brand'] = evidence['brand']
    if summary_only:
        return dict(snapshot=page)
    return dict(snapshot=page, plans=plans, **sales_pricing.read(db), platforms=[r[0] for r in db.execute('SELECT platform FROM sd_rates ORDER BY platform')])


def verify_assignment(db, line, source):
    reviewed=db.execute('SELECT * FROM sd_reviewed_assignments WHERE line_id=?',(source['row']['line_id'],)).fetchone()
    if reviewed and (not order_snapshot.assignment_matches(source['row'], reviewed['source_hash']) or
                     any(reviewed[k]!=line[k] for k in ('client','brand','platform','sku'))):
        raise ValueError('已确认的归属或原单有变化，请财务在批量核价撤销原归属后再核对')


def write(db, data, rights, who, today):
    """Validate the entire selection against one current, immutable source before inserting any row."""
    import sales_desk as desk
    if not rights['finance']:
        desk._denied()
    if data['action']=='batch_unassign':
        import finance_control
        key=desk._id(data)
        row=db.execute('SELECT ordered_at FROM sd_reviewed_assignments WHERE line_id=?',(key,)).fetchone()
        if data.get('confirmed') is not True or not row:
            raise ValueError('请核对待撤销的归属')
        finance_control.ensure_open_day(db,row['ordered_at'][:10])
        desk._text(data, 'note', '撤销依据', size=200)
        db.execute('DELETE FROM sd_reviewed_assignments WHERE line_id=?',(key,))
        return
    importing=data['action']=='batch_sheet'
    assigning=data['action']=='batch_assign'
    items = data.get('rows')
    if data.get('confirmed') is not True or not isinstance(items,list) or not 1 <= len(items) <= order_snapshot.PAGE_SIZE:
        raise ValueError('请核对选中的商品、归属和价格后确认，每批最多 50 行')
    note = desk._text(data, 'note', '核价依据', False, 200)
    fields=ROW_KEYS-{'supply','sale'} if assigning else ROW_KEYS
    if importing:
        fields=ROW_KEYS | {'order_no','sku','qty'}
        if not note:
            raise ValueError('请填写客户价表或合同依据')
    if assigning and not note:
        raise ValueError('请先填写归属核对依据')
    if any(not isinstance(i,dict) or set(i)!=fields for i in items):
        raise ValueError('批量核价行字段不正确')
    keys = [desk._id(i) for i in items]
    if len(set(keys)) != len(keys):
        raise ValueError('不得重复选择同一商品行')
    live = desk._sources(keys)
    if any(k not in live for k in keys):
        raise ValueError('订单已变化或不在当前同步窗口，请重新读取后核对')
    shops = defaultdict(set)
    clients, brands, existing, _, live, reviewed = _matches(db,[live[k]['row'] for k in keys],shops=shops)
    if existing:
        raise ValueError('已核价的商品行不能重复提交')
    rules = {k:invoice_need.agreement(db,live[k]['row']) for k in keys}
    if any(invoice_need.signed(_signature(live[k]['row'],clients,brands,shops), rules[k]) != i['signature'] for k,i in zip(keys,items)):
        raise ValueError('订单或归属依据已变化，请重新读取后核对')
    cutoff = db.execute('SELECT closed_through FROM fin_control WHERE id=1').fetchone()
    if not assigning:
        evidence = sales_review.Evidence()
        evidence.inspect(db,[live[key]['row'] for key in keys])
    lines = []
    for n,(key,item) in enumerate(zip(keys,items),1):
        current = live[key]
        row = current['row']
        pairs = clients[customer_key(row)]
        names = brands[(row['sku'],row['goods_name'])]
        terms = rules[key]
        if terms and (invoice_need.agreement_block(terms) or item['client'] != terms['client']):
            raise ValueError(f'第 {n} 行{invoice_need.CHECK}')
        problem = _block(row,current['stale'],cutoff)
        problem = problem or _assignment_block(row,reviewed.get(key),pairs,names)
        if not assigning:
            problem = problem or price_block(row,item,reviewed.get(key))
            if not problem:
                problem = '、'.join(evidence.problems(row,desk._num(item,'supply','供货单价'),item['brand']))
        if problem:
            raise ValueError(f'第 {n} 行{problem}')
        if importing:
            import sales_price_sheet
            sales_price_sheet.verify(row,item,n,data.get('confirm_variance'))
        if assigning:
            if key in reviewed:
                raise ValueError(f'第 {n} 行已确认过归属，请先核对旧记录')
            line=dict(client=desk._text(item,'client','客户'),brand=desk._text(item,'brand','品牌'),
                      platform=desk._text(item,'platform','销售平台'))
        else:
            body = dict(item, sku=row['sku'], note=note, signature=current['signature'])
            if terms:
                body['distribution_token'] = terms['token']
            body.update({k:data[k] for k in ('business_type','confirm_variance') if k in data})
            line = desk._save_line(db, body, None, rights, actor=who['name'], batch_source=current)
        pairs.add((line['client'],line['platform']))
        names.add(line['brand'])
        if len(pairs)>1 or len(names)>1:
            raise ValueError(f'第 {n} 行与同单客户、平台或同商品品牌有冲突，请单独核对')
        if assigning:
            lines.append((key,order_snapshot.assignment_hash(row),row['order_no'],row['ordered_at'],row['sku'],row['goods_name'],
                          line['client'],line['brand'],line['platform'],who['name'],today,note))
            continue
        if line['price_source']=='单行手填':
            if desk._match(db,line['client'],line['sku'],row['ordered_at'][:10]):
                raise ValueError(f'第 {n} 行与价目表不一致，改价请单独核对')
            if not note:
                raise ValueError('无价目时请填写核价依据')
            line['price_source']='逐单价表' if importing else '批量手填'
        lines.append(line)
    if assigning:
        db.executemany('INSERT INTO sd_reviewed_assignments VALUES(?,?,?,?,?,?,?,?,?,?,?,?)',lines)
        return
    store_prices(db, lines)


def store_prices(db, lines):
    """Only after every candidate was checked against the same pre-insert ledger."""
    import sales_desk as desk
    if any(line['price_source']=='批量手填' for line in lines):
        if len({(l['client'],l['brand'],l['platform'],l['sku'],l['source']['goods_name'],
                 l['source']['spec'],l['source']['barcode'],l['source']['unit'],l['source']['trade_unit'],
                 l['supply'],l['sale'],l['price_source']) for l in lines}) != 1:
            raise ValueError('手填单价仅适用于同客户、品牌、平台、货号品名、规格条码、单位且均无价目的商品行')
    for line in lines:
        row = line['source']
        db.execute('INSERT INTO sd_lines VALUES(?,?,?)', (row['line_id'],row['ordered_at'][:10],desk._json(line)))
        remember(db,line)
