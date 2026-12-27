"""Four names, one reviewed item. A template never approves another sale."""
import json
import re
import invoice_match
import invoice_names


def init(db):
    db.executescript("""
    CREATE TABLE IF NOT EXISTS sd_name_rules(
      id INTEGER PRIMARY KEY, context TEXT NOT NULL, supplier TEXT NOT NULL,
      incoming TEXT NOT NULL, snapshot TEXT NOT NULL, active INTEGER NOT NULL DEFAULT 1);
    CREATE UNIQUE INDEX IF NOT EXISTS sd_active_name_rule
      ON sd_name_rules(context,supplier,incoming) WHERE active=1;
    """)


def context(line):
    s = line['source']
    return json.dumps([line['client'], line['brand'], line['sku'], s['sku'], s['goods_name']], ensure_ascii=False)


def _same_spec(a, b):
    left, right = invoice_names._full(a), invoice_names._full(b)
    if left == right:
        return True
    # Only complete measurements can be normalised. A model or colour
    # suffix must still match literally. Do not discard packaging counts.
    dose = r'\d+(?:\.\d+)?(?:毫升|毫克|千克|公斤|升|克|kg|mg|ml|g|l)'
    simple = rf'(?:{dose}(?:[×x*]\d+)?|\d+[×x*]{dose})'
    return bool(re.fullmatch(simple,left) and re.fullmatch(simple,right)
                and invoice_names._measures(left) == invoice_names._measures(right))


def _name_conflict(product, *labels):
    # Recheck old approvals as well as new mappings. A past approval may
    # predate pack-size checks. Never silently rewrite its stored evidence.
    reference = invoice_names._stock_measures(product)
    for text in labels:
        values = invoice_names._measures(text)
        if reference and not values.issubset(reference):
            return True
        reference = reference or values
    return False


class Inventory:
    """One stock lookup per request. Never break ties by fuzzy rank or list order."""

    def __init__(self, products):
        from collections import defaultdict
        self.products = products
        self.by_code = defaultdict(set)
        self.by_barcode = defaultdict(set)
        self.by_name = defaultdict(set)
        for key, p in products.items():
            for code in (key, p['code'], p['barcode'], key.split(':')[-1]):
                if code:
                    self.by_code[code].add(key)
            if p['barcode']:
                self.by_barcode[p['barcode']].add(key)
            if p['name']:
                name = invoice_names._full(p['name'])
                self.by_name[name].add(key)
                self.by_name[name + invoice_names._full(p['spec'])].add(key)

    def lookup(self, source, sku):
        codes = self.by_code.get(sku) or self.by_code.get(source['sku'], set())
        barcode = source.get('barcode')
        scanned = self.by_barcode.get(barcode, set())
        named = self.by_name.get(invoice_names._full(source['goods_name']), set())
        keys = codes or scanned or named
        via = 'SKU' if codes else '条码' if scanned else '库存全称'
        if not keys:
            return [], '', '未匹配库存'
        if scanned and not keys.intersection(scanned):
            return [], '', '货号与条码不符'
        candidates = keys.intersection(scanned) if scanned else keys
        if barcode:
            candidates = {k for k in candidates if self.products[k]['barcode'] in ('', barcode)}
            if not candidates:
                return [], '', '库存条码不符'
            if scanned and codes:
                via += ' + 条码'
        spec = source.get('spec', '')
        if spec:
            matches = {k for k in candidates if _same_spec(self.products[k]['spec'],spec)}
            if matches:
                candidates = matches
                via += ' + 规格'
        detail = dict(name=source['goods_name'], spec=spec)
        clean = sorted(k for k in candidates if not invoice_names.measure_conflict(detail,self.products[k]))
        if not clean:
            return [], '', '库存规格不符'
        if len(clean) != 1:
            return clean, '', '多个货主或规格'
        p = self.products[clean[0]]
        if spec and p['spec'] and not _same_spec(spec,p['spec']):
            return [], '', '库存规格待核对'
        return clean, via, ''


def check_product(inventory, source, sku, product):
    if inventory.products.get(product['sku']) != product:
        raise ValueError('库存规格已变化，请重新确认四方映射')
    if source.get('barcode') and product.get('barcode') and source['barcode'] != product['barcode']:
        raise ValueError('库存条码不符，请核实原单')
    if source.get('spec') and product.get('spec') and not _same_spec(source['spec'],product['spec']):
        raise ValueError('库存规格不符，请核实原单')
    exact, _, issue = inventory.lookup(source,sku)
    if issue in ('货号与条码不符','库存条码不符','库存规格不符','库存规格待核对'):
        raise ValueError(issue+'，请先核实原单与库存')
    if exact and product['sku'] not in exact:
        raise ValueError('所选库存与订单货号冲突，请先核实 SKU')


def _imports(db, products, ids):
    for row in db.execute("""SELECT scope,source_name,source_spec,product FROM invoice_name_log WHERE id IN
            (SELECT MAX(id) FROM invoice_name_log GROUP BY scope,source_key)
            AND product IS NOT NULL ORDER BY id DESC"""):
        p = json.loads(row['product'])
        if p['sku'] not in ids or products.get(p['sku']) != p:
            continue
        if not invoice_names.measure_conflict(dict(name=row['source_name'],spec=row['source_spec']),p):
            yield dict(supplier=row['scope'], incoming=row['source_name'], sku=p['sku'])


def _history(db, keys, products, imports):
    """One read per page. Never revive a revoked or reassigned supplier label."""
    if not keys:
        return {}
    marks = ','.join('?' for _ in keys)
    rules = db.execute(f"""SELECT context,snapshot FROM sd_name_rules
        WHERE active=1 AND context IN ({marks}) ORDER BY id DESC""",tuple(keys))
    active = {(i['supplier'],i['incoming'],i['sku']) for i in imports}
    candidates = []
    for key, snapshot in rules:
        item = json.loads(snapshot)
        sku = item['product']['sku']
        if (sku in keys[key] and products.get(sku)==item['product']
                and not _name_conflict(item['product'],item['incoming'],item['ledger'],item['outgoing'])):
            candidates.append((key,item,(item['supplier'],item['incoming'],sku)))
    retired = set()
    if any(identity not in active for _,_,identity in candidates):
        # Restrict the history read to the supplier names in this page of sale templates.
        wanted = sorted({identity[0] for _,_,identity in candidates if identity not in active})
        for start in range(0,len(wanted),400):
            group = wanted[start:start+400]
            marks = ','.join('?' for _ in group)
            logs = db.execute(f"""SELECT scope,source_name,product FROM invoice_name_log
                WHERE product IS NOT NULL AND scope IN ({marks})""",group)
            for supplier, incoming, product in logs:
                retired.add((supplier,incoming,json.loads(product)['sku']))
    result = {}
    for key,item,identity in candidates:
        if identity in active or identity not in retired:
            result.setdefault(key,[]).append(item)
    return result


def alignment(db, page, *, stock=None):
    """Finance-only, read-only comparison of order, live inventory and actual bill names."""
    import order_snapshot
    import invoice_need
    import sales_adjustments
    rows = page['rows']
    if not rows:
        return
    if stock is None:
        try:
            stock = Inventory(invoice_names._products())
        except ValueError as exc:
            stock = Inventory({})
            page['stock_error'] = str(exc)
    marks = ','.join('?' for r in rows)
    sql = f'SELECT line_id,payload FROM ({sales_adjustments.effective_sql()}) WHERE line_id IN ({marks})'
    lines = {key: json.loads(payload) for key,payload in db.execute(sql, [r['line_id'] for r in rows])}
    ids = [r['line_id'] for r in rows]
    drafts = {(key, identity):json.loads(payload) for key,identity,payload in db.execute(
        f'SELECT line_id,identity,payload FROM sd_incoming_drafts WHERE line_id IN ({marks})', ids)}
    exempt = set(map(tuple, db.execute(
        f"SELECT line_id,identity FROM sd_invoice_needs WHERE need='none' AND line_id IN ({marks})", ids)))
    linked, contexts = set(), {}
    for source in rows:
        line = lines.get(source['line_id'])
        conflict = bool(line and not order_snapshot.source_matches(line['source'],source))
        if conflict:
            line = None
        exact, via, issue = stock.lookup(source, line['sku'] if line else source['sku'])
        product = stock.products[exact[0]] if len(exact) == 1 else None
        invoice = (line or {}).get('invoice') or {}
        mapping = invoice.get('name_map') or (line or {}).get('name_map') or {}
        ticket = (line or {}).get('incoming_invoice') or invoice
        identity = ((source['line_id'],invoice_need._choice_identity(source,invoice_need.agreement(db,source)))
                    if drafts or exempt else None)
        applicable = not line or invoice_need.matches_unpriced(line,source)
        draft = drafts.get(identity) if applicable and not ticket and not conflict else None
        if conflict:
            issue = '原单已变化'
        elif page['state'] != 'ready':
            issue = '原单已过期'
        elif mapping and product != mapping['product']:
            try:
                check_product(stock,source,line['sku'],mapping['product'])
            except ValueError:
                issue = '已审映射需复核'
            else:
                product, via, issue = mapping['product'], '人工确认', ''
        if not issue and draft and mapping and any(draft[k]!=mapping[k] for k in ('supplier','incoming')):
            issue = '草稿与映射不符'
        if not issue and product and _name_conflict(product, source['goods_name'],
                ticket.get('incoming'), (draft or {}).get('incoming'), mapping.get('incoming'),
                mapping.get('ledger'), mapping.get('outgoing'), invoice.get('name')):
            issue = '票面规格或包装倍数不符'
        if source['status'] in {'5010','5020','5030','4121','4122'}:
            issue = '订单取消或取消中'
        info = dict(product=product, via=via, exempt=line.get('invoice_need')=='none' if line else identity in exempt,
                    issue=issue, priced=bool(line), mapped=bool(mapping), draft=bool(draft),
                    incoming=ticket.get('incoming') or (draft or {}).get('incoming') or mapping.get('incoming'),
                    supplier=ticket.get('supplier') or (draft or {}).get('supplier') or mapping.get('supplier'),
                    recorded=bool(ticket.get('incoming')), ledger=mapping.get('ledger') or source['goods_name'],
                    outgoing=invoice.get('name') or mapping.get('outgoing') or source['goods_name'])
        source['alignment'] = info
        if product and not issue and not info['incoming']:
            linked.add(product['sku'])
            if line:
                contexts.setdefault(context(line),set()).add(product['sku'])
    if not linked:
        return
    choices = {}
    imports = list(_imports(db, stock.products, linked))
    history = _history(db,contexts,stock.products,imports)
    for entry in imports:
        choices.setdefault(entry['sku'], set()).add((entry['supplier'], entry['incoming']))
    for source in rows:
        info = source['alignment']
        if info['incoming'] or info['issue'] or not info['product']:
            continue
        sku = info['product']['sku']
        previous = history.get(context(lines[source['line_id']]),[]) if info['priced'] else []
        matches = {(t['supplier'],t['incoming']) for t in previous if t['product']['sku']==sku}
        if matches:
            info['history'] = True
        else:
            matches = choices.get(sku, set())
        if len(matches) == 1:
            info['supplier'], info['incoming'] = next(iter(matches))
        elif matches:
            info['issue'] = '多个进项品名'


def draft_options(db, source):
    # No customer-specific sale templates on unpriced lines.
    try:
        stock = Inventory(invoice_names._products())
    except ValueError:
        return {}
    exact, via, issue = stock.lookup(source, source['sku'])
    return dict(exact=exact, via=via, issue=issue,
                imports=list(_imports(db,stock.products,exact)) if len(exact)==1 else [])


def options(db, line, live=None):
    try:
        products = invoice_names._products()
    except ValueError as exc:
        return dict(error=str(exc), products=[], templates=[], imports=[])
    import order_snapshot
    source = line['source']
    if live and order_snapshot.source_matches(source,live['row']):
        source = live['row']
    query = dict(name=source['goods_name'], sku=line['sku'])
    ranked = invoice_match.rank([query], list(products.values()))[0]
    stock = Inventory(products)
    exact, via, issue = stock.lookup(source,line['sku'])
    ids = dict.fromkeys(exact or [p['sku'] for p in ranked] + list(products))
    imports = list(_imports(db,products,ids)) if exact else []
    key = context(line)
    templates = _history(db,{key:ids},products,imports).get(key,[]) if not issue else []
    conflict = ''
    if line.get('name_map'):
        try:
            check_product(stock,source,line['sku'],line['name_map']['product'])
        except ValueError as exc:
            conflict = str(exc)
    return dict(products=[products[k] for k in ids], templates=templates, imports=imports,
                exact=exact, via=via, issue=issue, conflict=conflict, suggested=[p['sku'] for p in ranked])


def review(db, line, data, actor, today, live=None):
    import sales_desk as desk
    if line.get('invoice') and not line['invoice'].get('withdrawn'):
        raise ValueError('已有申请，不能覆盖已核对的票面信息')
    if data.get('confirmed') is not True:
        raise ValueError('请人工核对四方品名及规格')
    if data['action']=='alias_remove':
        old = line.pop('name_map', None)
        if not old:
            raise ValueError('本行没有已确认的映射')
        db.execute('UPDATE sd_name_rules SET active=0 WHERE id=? AND context=?',(old['id'],context(line)))
        return
    product = data.get('product')
    if not isinstance(product,dict) or not isinstance(product.get('sku'),str):
        raise ValueError('请选择吉客云库存规格')
    check_product(Inventory(invoice_names._products()), (live or {}).get('row') or line['source'],line['sku'],product)
    fields = {k:desk._text(data,k,label) for k,label in [('supplier','供应商'),('incoming','进项品名'),
              ('ledger','台账品名'),('outgoing','销项品名'),('reason','核对依据')]}
    actual = line.get('incoming_invoice')
    if actual and any(fields[k]!=actual[k] for k in ('supplier','incoming')):
        raise ValueError('供应商或进项品名与已登记的进项发票不符')
    if _name_conflict(product, line['source']['goods_name'], fields['incoming'],fields['ledger'],fields['outgoing']):
        raise ValueError('品名中的规格或包装倍数与库存规格冲突，请先核对')
    key = context(line)
    old = line.get('name_map')
    if old:
        db.execute('UPDATE sd_name_rules SET active=0 WHERE id=? AND context=?',(old['id'],key))
    args = (key, fields['supplier'], fields['incoming'])
    db.execute('UPDATE sd_name_rules SET active=0 WHERE context=? AND supplier=? AND incoming=?',args)
    rid = db.execute("INSERT INTO sd_name_rules(context,supplier,incoming,snapshot) VALUES(?,?,?,'{}')",args).lastrowid
    snapshot = dict(fields, id=rid, product=product, actor=actor, day=today, context=key)
    db.execute('UPDATE sd_name_rules SET snapshot=? WHERE id=?',(desk._json(snapshot),rid))
    line['name_map'] = snapshot


def verify(line, incoming, outgoing):
    mapped = line.get('name_map')
    source = line['source']
    product = mapped['product'] if mapped else dict(name=source['goods_name'],spec=source.get('spec',''))
    if _name_conflict(product, source['goods_name'], incoming, (mapped or {}).get('ledger'), outgoing):
        raise ValueError('开票品名的规格或包装倍数不符，请重新核对')
    if mapped:
        if (mapped['context'] != context(line) or incoming != mapped['incoming']
                or outgoing != mapped['outgoing']):
            raise ValueError('票面品名与已审核的四方映射不一致，请重新核对')
    elif line.get('incoming_invoice'):
        if incoming != line['incoming_invoice']['incoming'] or outgoing != line['source']['goods_name']:
            raise ValueError('须沿用已核进项品名和原单销项品名，其他品名请先确认四方映射')
    elif incoming != line['source']['goods_name'] or outgoing != incoming:
        raise ValueError('进票品名、台账商品名、销票品名必须一致，异名请先确认四方映射')
