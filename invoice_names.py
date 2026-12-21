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


def _saved(db,scope):
    sql = """SELECT * FROM invoice_name_log WHERE id IN
             (SELECT MAX(id) FROM invoice_name_log WHERE scope=? GROUP BY source_key)
             AND product IS NOT NULL ORDER BY id DESC"""
    return {r['source_key']:dict(id=r['id'],name=r['source_name'],sku=r['source_sku'],
            owner=r['owner'],spec=r['source_spec'], product=json.loads(r['product']),actor=r['actor'],
            time=r['reviewed_at']) for r in db.execute(sql,(scope,))}


def _stamp(db,scope):
    return db.execute('SELECT COALESCE(MAX(id),0) FROM invoice_name_log WHERE scope=?',(scope,)).fetchone()[0]


def run(db,data,who):
    import sales_desk, invoice_match, invoice_import
    scope = sales_desk._text(data,'scope','供应商或来源',size=100)
    action = data.get('action')
    version = _stamp(db,scope)
    saved = _saved(db,scope)
    if action == 'names_list':
        return dict(mappings=list(saved.values()),revision=version)
    if action == 'names_match':
        content = data.get('content')
        if not isinstance(content,str) or len(content)>4*1024*1024:
            raise ValueError('请上传不超过 3 MB 的表格')
        try:
            raw=base64.b64decode(content,validate=True)
        except ValueError:
            raise ValueError('未能读取表格') from None
        rows = invoice_import.parse_file(sales_desk._text(data,'filename','文件名',size=255),raw)
        products = _products()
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
        import finance_files
        finance_files.record(db, who, 'names', data['filename'], scope, raw)
        return dict(rows=rows,products=list(products.values()),revision=version)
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
        for row in entries:
            key=_key(row)
            target=row.get('product')
            if not isinstance(target,dict) or not isinstance(target.get('sku'),str) or products.get(target['sku'])!=target:
                raise ValueError('吉客云商品已变化，请重新上传核对')
            if key in unique and unique[key][1]!=target:
                raise ValueError('相同来源品名与货号选择了不同规格，请统一后再保存')
            unique[key]=(row,target)
        changes=list(unique.values())
    else:
        raise ValueError('未知的品名操作')
    for row,product in changes:
        db.execute("""INSERT INTO invoice_name_log(source_key,scope,source_name,source_sku,owner,source_spec,product,actor)
                      VALUES(?,?,?,?,?,?,?,?)""",(_key(row),scope,*_source(row),
                       json.dumps(product,ensure_ascii=False) if product else None,who['name']))
    return dict(ok=True,count=len(changes),revision=_stamp(db,scope))
