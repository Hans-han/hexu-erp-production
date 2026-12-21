"""Four names, one reviewed item. A template never approves another sale."""
import json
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


def options(db, line):
    try:
        products = invoice_names._products()
    except ValueError as exc:
        return dict(error=str(exc), products=[], templates=[], imports=[])
    source = line['source']
    query = dict(name=source['goods_name'], sku=line['sku'])
    ranked = invoice_match.rank([query], list(products.values()))[0]
    # Only a unique, exact code can be preselected. Ambiguous goods numbers
    # require explicit owner and variant selection.
    def identities(code):
        if not code:
            return []
        if code in products:
            return [code]
        return [p['sku'] for p in products.values()
                if code in (p['code'],p['barcode'],p['sku'].split(':')[-1])]
    exact = identities(line['sku']) or identities(source['sku'])
    templates = []
    for row in db.execute('SELECT snapshot FROM sd_name_rules WHERE context=? AND active=1 ORDER BY id DESC',
                          (context(line),)):
        item = json.loads(row[0])
        if products.get(item['product']['sku']) == item['product']:
            templates.append(item)
    imports = []
    for row in db.execute("""SELECT scope,source_name,product FROM invoice_name_log WHERE id IN
            (SELECT MAX(id) FROM invoice_name_log GROUP BY scope,source_key)
            AND product IS NOT NULL ORDER BY id DESC"""):
        p = json.loads(row['product'])
        if products.get(p['sku']) == p:
            imports.append(dict(supplier=row['scope'], incoming=row['source_name'], sku=p['sku']))
    ids = dict.fromkeys(exact or [p['sku'] for p in ranked] + list(products))
    imports = [item for item in imports if item['sku'] in ids]
    templates = [item for item in templates if item['product']['sku'] in ids]
    return dict(products=[products[k] for k in ids], templates=templates, imports=imports,
                exact=exact, suggested=[p['sku'] for p in ranked])


def review(db, line, data, actor, today):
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
    choices = options(db,line)
    if choices['exact'] and product['sku'] not in choices['exact']:
        raise ValueError('所选库存与订单货号冲突，请先核实 SKU')
    if product not in choices['products']:
        raise ValueError('库存商品已变化，请重新核对')
    fields = {k:desk._text(data,k,label) for k,label in [('supplier','供应商'),('incoming','进项品名'),
              ('ledger','台账品名'),('outgoing','销项品名'),('reason','核对依据')]}
    actual = line.get('incoming_invoice')
    if actual and any(fields[k]!=actual[k] for k in ('supplier','incoming')):
        raise ValueError('供应商或进项品名与已登记的进项发票不符')
    def measures(text):
        return {(n,u) for n,u in invoice_match._numbers(text) if u}
    reference = measures(product['name']+' '+product['spec'])
    for text in (line['source']['goods_name'], fields['incoming'],fields['ledger'],fields['outgoing']):
        values = measures(text)
        if reference and values and not values.issubset(reference):
            raise ValueError('品名中的规格与库存规格冲突，请先核对')
        reference = reference or values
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
    if mapped:
        if (mapped['context'] != context(line) or incoming != mapped['incoming']
                or outgoing != mapped['outgoing']):
            raise ValueError('票面品名与已审核的四方映射不一致，请重新核对')
    elif line.get('incoming_invoice'):
        if incoming != line['incoming_invoice']['incoming'] or outgoing != line['source']['goods_name']:
            raise ValueError('须沿用已核进项品名和原单销项品名，其他品名请先确认四方映射')
    elif incoming != line['source']['goods_name'] or outgoing != incoming:
        raise ValueError('进票品名、台账商品名、销票品名必须一致，异名请先确认四方映射')
