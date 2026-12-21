"""Finance review of unregistered sales lines. No payment, invoice or stock posting."""
from collections import defaultdict
import hashlib
import json
import os

import order_snapshot
import sales_pricing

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
            goods_name TEXT NOT NULL, client TEXT NOT NULL, brand TEXT NOT NULL, platform TEXT NOT NULL);
        CREATE INDEX IF NOT EXISTS sd_assignment_order ON sd_assignment(order_no,ordered_at);
        CREATE INDEX IF NOT EXISTS sd_assignment_product ON sd_assignment(sku,goods_name);
    """)
    for rec in db.execute("""SELECT s.payload FROM sd_lines s LEFT JOIN sd_assignment a
                            ON s.line_id=a.line_id WHERE a.line_id IS NULL"""):
        remember(db, json.loads(rec[0]))


def remember(db, line):
    row = line['source']
    db.execute('DELETE FROM sd_reviewed_assignments WHERE line_id=?',(row['line_id'],))
    db.execute("""INSERT INTO sd_assignment VALUES(?,?,?,?,?,?,?,?)
        ON CONFLICT(line_id) DO UPDATE SET sku=excluded.sku, client=excluded.client,
            brand=excluded.brand, platform=excluded.platform""",
        (row['line_id'], row['order_no'], row['ordered_at'], line['sku'], row['goods_name'],
         line['client'], line['brand'], line['platform']))


def _matches(db, rows):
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
    candidates = [r[0] for r in db.execute(f"""SELECT line_id FROM sd_assignment
                   WHERE order_no IN ({slots(orders)}) OR sku IN ({slots(skus)})""", orders+skus)]
    reviewed = {r['line_id']:dict(r) for r in db.execute(f"""SELECT * FROM sd_reviewed_assignments
                WHERE order_no IN ({slots(orders)}) OR sku IN ({slots(skus)}) OR line_id IN ({slots(keys)})""",
                orders+skus+keys)}
    live = desk._sources(list(set(keys + candidates + list(reviewed))))
    for key, entry in reviewed.items():
        current = live.get(key)
        if not current or current['stale'] or current['signature']!=entry['source_hash']:
            entry['changed'] = True
            continue
        customers[entry['order_no'],entry['ordered_at']].add((entry['client'],entry['platform']))
        brands[entry['sku'],entry['goods_name']].add(entry['brand'])
    if any(r['line_id'] not in live or live[r['line_id']]['row'] != r for r in rows):
        raise ValueError('销售快照有变化，请刷新后再核对')
    for start in range(0, len(candidates), 500):
        batch = candidates[start:start+500]
        for key, payload in db.execute(f"SELECT line_id,payload FROM sd_lines WHERE line_id IN ({slots(batch)})", batch):
            if key not in live:
                continue
            saved = json.loads(payload)
            original = saved['source']
            if desk._hold(saved, live[key]) or original['status'] in desk.VOID or original['gift'] == 1:
                continue
            customers[(original['order_no'],original['ordered_at'])].add((saved['client'],saved['platform']))
            brands[(saved['sku'],original['goods_name'])].add(saved['brand'])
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


def _signature(row, clients, brands):
    import sales_desk as desk
    pairs = clients[(row['order_no'],row['ordered_at'])]
    names = brands[(row['sku'],row['goods_name'])]
    return hashlib.sha256(desk._json([row, sorted(pairs), sorted(names)]).encode()).hexdigest()


def _block(row, stale, cutoff):
    import sales_desk as desk
    if stale:
        return '同步已超过 24 小时'
    if row['status'] in desk.VOID or row['status'] == '4121':
        return '已取消或取消中'
    if not cutoff or row['ordered_at'][:10] <= cutoff[0]:
        return '已关账'
    if not row['sku'] or not row['goods_name']:
        return '缺货号或品名，需单独核对'
    if row['gift'] == 1:
        return '赠品，需单独核对'
    return ''


def read(db, data):
    page = order_snapshot.page(os.getenv('ERP_JKY_ORDERS_FILE'), q=data.get('q',''), offset=data.get('offset',0))
    rows = page['rows']
    if not rows:
        return dict(snapshot=page, plans=[], platforms=[])
    clients, brands, existing, plans, live, reviewed = _matches(db, rows)
    cutoff = db.execute('SELECT closed_through FROM fin_control WHERE id=1').fetchone()
    for row in rows:
        signature = _signature(row,clients,brands)
        pairs = clients[(row['order_no'],row['ordered_at'])]
        names = brands[(row['sku'],row['goods_name'])]
        saved = existing.get(row['line_id'])
        block = '已核价' if saved else _block(row, page['state'] != 'ready', cutoff)
        assignment=reviewed.get(row['line_id'])
        if not block and assignment and assignment.get('changed'):
            block='原单已变，请撤销旧归属后重新核对'
        if not block and (len(pairs) > 1 or len(names) > 1):
            block = '归属冲突，需单独核对'
        client, platform = next(iter(pairs)) if len(pairs) == 1 else ('','')
        row.update(signature=signature, source_signature=live[row['line_id']]['signature'],
                   block=block, registered=saved, assignment=assignment, client=client, platform=platform,
                   brand=next(iter(names)) if len(names)==1 else '')
    return dict(snapshot=page, plans=plans, **sales_pricing.read(db), platforms=[r[0] for r in db.execute('SELECT platform FROM sd_rates ORDER BY platform')])


def verify_assignment(db, line, source):
    reviewed=db.execute('SELECT * FROM sd_reviewed_assignments WHERE line_id=?',(source['row']['line_id'],)).fetchone()
    if reviewed and (reviewed['source_hash']!=source['signature'] or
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
    clients, brands, existing, _, live, reviewed = _matches(db,[live[k]['row'] for k in keys])
    if existing:
        raise ValueError('已核价的商品行不能重复提交')
    if any(_signature(live[k]['row'],clients,brands) != i['signature'] for k,i in zip(keys,items)):
        raise ValueError('订单或归属依据已变化，请重新读取后核对')
    cutoff = db.execute('SELECT closed_through FROM fin_control WHERE id=1').fetchone()
    lines = []
    for n,(key,item) in enumerate(zip(keys,items),1):
        current = live[key]
        row = current['row']
        problem = _block(row,current['stale'],cutoff)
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
            body.update({k:data[k] for k in ('business_type','confirm_variance') if k in data})
            line = desk._save_line(db, body, None, rights, actor=who['name'], batch_source=current)
        pairs = clients[(row['order_no'],row['ordered_at'])]
        names = brands[(row['sku'],row['goods_name'])]
        pairs.add((line['client'],line['platform']))
        names.add(line['brand'])
        if len(pairs)>1 or len(names)>1:
            raise ValueError(f'第 {n} 行与同单客户、平台或同商品品牌有冲突，请单独核对')
        if assigning:
            lines.append((key,current['signature'],row['order_no'],row['ordered_at'],row['sku'],row['goods_name'],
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
    if any(line['price_source']=='批量手填' for line in lines):
        if len({(l['client'],l['platform'],l['sku'],l['source']['goods_name'],
                 l['supply'],l['sale'],l['price_source']) for l in lines}) != 1:
            raise ValueError('手填单价仅适用于同客户、同平台、同货号品名且均无价目的商品行')
    for line in lines:
        row = line['source']
        db.execute('INSERT INTO sd_lines VALUES(?,?,?)', (row['line_id'],row['ordered_at'][:10],desk._json(line)))
        remember(db,line)
