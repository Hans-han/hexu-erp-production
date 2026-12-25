"""Internal, human-reviewed aliases. No changes to orders, ticket names or source stock."""
import base64
import json
import hashlib

def init(db):
    import finance_files
    finance_files.init(db)
    db.executescript("""
    CREATE TABLE IF NOT EXISTS invoice_name_log(
        id INTEGER PRIMARY KEY, source_key TEXT NOT NULL, scope TEXT NOT NULL,
        source_name TEXT NOT NULL, source_sku TEXT NOT NULL, owner TEXT NOT NULL, source_spec TEXT NOT NULL,
        product TEXT, actor TEXT NOT NULL, reviewed_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP);
    CREATE INDEX IF NOT EXISTS invoice_names_scope ON invoice_name_log(scope,source_key,id);
    """)


def _source(row):
    if not isinstance(row,dict):
        raise ValueError('请核对原始品名行')
    values = [row.get(k,'') for k in ('name','sku','owner','spec')]
    if any(not isinstance(v,str) or len(v)>512 for v in values) or not values[0].strip():
        raise ValueError('品名不能为空，品名及标识最多 512 字')
    return [v.strip() for v in values]


def _key(row):
    return hashlib.sha256(json.dumps(_source(row)).encode()).hexdigest()


def _products():
    import invoice_match
    return {p['sku']:p for p in invoice_match.catalog()}


def _latest(db,scope):
    sql = """SELECT * FROM invoice_name_log WHERE id IN
             (SELECT MAX(id) FROM invoice_name_log WHERE scope=? GROUP BY source_key)
             ORDER BY id DESC"""
    return {r['source_key']:dict(id=r['id'],name=r['source_name'],sku=r['source_sku'],
            owner=r['owner'],spec=r['source_spec'],product=json.loads(r['product']) if r['product'] else None,actor=r['actor'],
            time=r['reviewed_at']) for r in db.execute(sql,(scope,))}


def _stamp(db,scope):
    return db.execute('SELECT COALESCE(MAX(id),0) FROM invoice_name_log WHERE scope=?',(scope,)).fetchone()[0]


def _full(value):
    # Do not strip decimal points, model suffixes, punctuation or package counts.
    import invoice_match
    return ''.join(invoice_match._text(value).split())


def _stock_index(products):
    from collections import defaultdict
    index = defaultdict(list)
    for p in products.values():
        name, spec = _full(p['name']), _full(p['spec'])
        for key in {name, name + spec}:
            index[key].append(p)
    return index


def _measures(text):
    # Use the same units as four-name review. Bare numbers can be abbreviations.
    import invoice_match
    return {format(n.normalize(),'f')+u for n,u in invoice_match._numbers(text) if u}


def _source_measures(row):
    return _measures(row['name']) | _measures(row.get('spec',''))


def _stock_measures(product):
    return _measures(product['name']+' '+product['spec'])


def measure_conflict(row, product):
    stock = _stock_measures(product)
    return bool(stock and not _source_measures(row).issubset(stock))


def _resolve(row, index):
    """Return all exact identities. A fuzzy score must never qualify for group approval."""
    import invoice_match
    name = row.get('stock_name')
    if not isinstance(name, str) or not _full(name):
        return [], '库存全称为空，请手动指定商品'
    matches = index.get(_full(name), [])
    if not matches:
        return [], '未找到该库存全称，请核对或另选商品'
    for field, label, values in (
        ('sku','SKU',lambda p:(p['sku'],p['code'],p['barcode'],p['sku'].split(':')[-1])),
        ('owner','货主',lambda p:(p['owner'],p['sku'].split(':')[1])),
        ('spec','规格',lambda p:(p['spec'],)),
    ):
        value = row.get(field)
        if value:
            matches = [p for p in matches if invoice_match._text(value) in
                       {invoice_match._text(v) for v in values(p)}]
            if not matches:
                return [], label+'与库存全称不符，请人工核对'
    if len(matches) != 1:
        return matches, '同名商品有 %d 个库存规格或货主，请选定一项' % len(matches)
    p = matches[0]
    source = _source_measures(row)
    stock = _stock_measures(p)
    if source and not source.issubset(stock):
        return matches, '票面规格与库存不符，请人工核实'
    return matches, ''


def _pair_rows(rows, products, saved):
    import invoice_match
    from collections import defaultdict
    index = _stock_index(products)
    targets = defaultdict(set)
    unresolved = []
    for row in rows:
        key = _key(row)
        targets[key].add(_full(row['stock_name']))
        old = saved.get(key)
        row['previous'] = old
        matches, problem = _resolve(row, index)
        row['options'] = [dict(sku=p['sku'],score=None,reason='库存全称匹配') for p in matches[:30]]
        if not matches:
            unresolved.append(row)
        if old and products.get(old['product']['sku']) != old['product']:
            row['stale'] = True
            problem = '历史商品已变化，请重新核对'
        elif old and not row['stock_name'].strip():
            row['history_sku'] = old['product']['sku']
            problem = '库存全称为空，已按历史映射预选，请复核规格和货主'
        elif old and len(matches)>1 and old['product'] in matches:
            row['history_sku'] = old['product']['sku']
            problem = '已按历史映射预选，请复核货主和规格'
        elif old and not problem and old['product'] != matches[0]:
            problem = '将替换历史映射，请逐行确认'
        row['issue'] = problem
        if len(matches)==1:
            row['exact_sku'] = matches[0]['sku']
    if unresolved:
        ranked = invoice_match.rank([dict(r,name=r['stock_name'].strip() or r['name']) for r in unresolved],list(products.values()))
        for row, options in zip(unresolved, ranked):
            row['options'] = [dict(sku=p['sku'],score=p['score'],reason=p['reason']) for p in options]
    for row in rows:
        key = _key(row)
        if len(targets[key])>1:
            row['issue'] = '同一发票品名对应不同库存全称，请核对或在表内补充 SKU、规格'
        row['bulk_ok'] = not row['issue']
        row['unchanged'] = bool(row['bulk_ok'] and row['previous'])


def _catalog_history(db, scope, key):
    return [dict(product=json.loads(r['product']) if r['product'] else None,
                 actor=r['actor'],time=r['reviewed_at'],id=r['id'])
            for r in db.execute("""SELECT id,product,actor,reviewed_at FROM invoice_name_log
                                 WHERE scope=? AND source_key=? ORDER BY id DESC""",(scope,key))]


def run(db,data,who):
    import sales_desk, invoice_match, invoice_import
    action = data.get('action')
    if action == 'names_template':
        import jobs
        book = jobs.xlsx(['发票品名','吉客云库存全称','SKU','货主','规格型号'], [])
        return dict(content=base64.b64encode(book).decode('ascii'))
    if action == 'names_sources':
        return dict(sources=[r[0] for r in db.execute(
            'SELECT scope FROM invoice_name_log GROUP BY scope ORDER BY MAX(id) DESC LIMIT 500')])
    scope = sales_desk._text(data,'scope','供应商或来源',size=100)
    if action == 'names_history':
        return dict(history=_catalog_history(db,scope,_key(data.get('entry'))))
    version = _stamp(db,scope)
    latest = _latest(db,scope)
    saved = {k:r for k,r in latest.items() if r['product'] is not None}
    inactive = {k:r for k,r in latest.items() if r['product'] is None}
    if action == 'names_list':
        for item in saved.values():
            if measure_conflict(item,item['product']):
                item['conflict'] = True
        return dict(mappings=list(saved.values()),inactive=list(inactive.values()),revision=version)
    if action == 'names_match':
        content = data.get('content')
        if not isinstance(content,str) or len(content)>4*1024*1024:
            raise ValueError('请上传不超过 3 MB 的表格')
        try:
            raw=base64.b64decode(content,validate=True)
        except ValueError:
            raise ValueError('未能读取表格') from None
        rows = invoice_import.parse_file(sales_desk._text(data,'filename','文件名',size=255),raw,
                                         no_header=data.get('no_header') is True)
        products = _products()
        if 'stock_name' in rows[0]:
            _pair_rows(rows, products, saved)
        else:
            choices = invoice_match.rank(rows,list(products.values()))
            if len(choices)!=len(rows):
                raise ValueError('推荐行数与原表不符，请重试')
            for row, candidates in zip(rows,choices):
                old = saved.get(_key(row))
                row['previous'] = old
                ids = list(dict.fromkeys(p['sku'] for p in candidates))
                reasons = {p['sku']:dict(score=p['score'],reason=p['reason']) for p in candidates}
                if old:
                    code=old['product']['sku']
                    if products.get(code)==old['product']:
                        ids = [code]+[i for i in ids if i!=code]
                        reasons[code]=dict(score=None,reason='历史映射，仍需复核 '+reasons.get(code,{}).get('reason',''))
                    else:
                        row['stale']=True
                row['options']=[dict(sku=i,**reasons[i]) for i in ids if i in products]
        for row in rows:
            row['measures'] = sorted(_source_measures(row))
            if _key(row) in inactive:
                row.update(inactive=True,bulk_ok=False,unchanged=False)
        stock_measures = {}
        if any(r['measures'] for r in rows):
            stock_measures = {k:sorted(_stock_measures(p)) for k,p in products.items()}
        import finance_files
        finance_files.record(db, who, 'names', data['filename'], scope, raw)
        return dict(rows=rows,products=list(products.values()),stock_measures=stock_measures,revision=version)
    if data.get('confirmed') is not True or data.get('revision')!=version:
        raise ValueError('请确认人工复核，映射变化后请重新读取')
    if action=='names_revoke':
        original=next((r for r in saved.values() if r['id']==data.get('id')),None)
        if not original:
            raise ValueError('该映射已变更，请刷新')
        changes=[(original,None)]
    elif action=='names_save':
        entries=data.get('entries')
        if not isinstance(entries,list) or not 1<=len(entries)<=1000:
            raise ValueError('请逐行勾选已复核的商品')
        products=_products()
        unique={}
        index = _stock_index(products) if any(isinstance(e,dict) and e.get("bulk") for e in entries) else None
        for row in entries:
            key=_key(row)
            target=row.get('product')
            if not isinstance(target,dict) or not isinstance(target.get('sku'),str) or products.get(target['sku'])!=target:
                raise ValueError('吉客云商品已变化，请重新上传核对')
            if key in inactive and (row.get('reactivate') is not True or row.get('bulk') is True):
                raise ValueError('映射已停用，请单独勾选确认重新启用')
            if measure_conflict(row,target):
                raise ValueError('发票品名「'+row['name']+'」与所选库存规格冲突，请更换商品或核对原表')
            if row.get('bulk') is True:
                matches, problem = _resolve(row, index)
                old = saved.get(key)
                if problem or matches != [target] or (old and old['product'] != target):
                    raise ValueError('库存或历史映射已变化，无法批量确认，请重新上传核对')
            if key in unique and unique[key][1]!=target:
                raise ValueError('相同来源品名与货号选择了不同规格，请统一后再保存')
            unique[key]=(row,target)
        changes=[pair for key,pair in unique.items()
                 if key not in saved or saved[key]['product'] != pair[1]]
    else:
        raise ValueError('未知的品名操作')
    for row,product in changes:
        db.execute("""INSERT INTO invoice_name_log(source_key,scope,source_name,source_sku,owner,source_spec,product,actor)
                      VALUES(?,?,?,?,?,?,?,?)""",(_key(row),scope,*_source(row),
                       json.dumps(product,ensure_ascii=False) if product else None,who['name']))
    return dict(ok=True,count=len(changes),revision=_stamp(db,scope))
