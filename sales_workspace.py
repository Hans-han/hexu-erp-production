"""Sales-only views and audited display labels. Never edit a Jackyun snapshot or an invoice."""
import base64
import hashlib
import json
import os
import re

import jobs
import order_snapshot
import sales_adjustments

FILENAMES = {'orders':'销售订单明细','statement':'销售与售后对账单','invoice':'财务待开票明细','price':'客户核价表','performance':'销售业绩'}
SOURCE_FIELDS = ('client','brand','platform')
PRODUCT_FIELDS = ('name','spec','barcode')
SALES_READS = ('source','invoice_meta','line','order_notes','performance','orders_excel')
SALES_WRITES = ('invoice_need','invoice_request','order_note','after')


def init(db):
    db.execute("""CREATE TABLE IF NOT EXISTS sd_display_history (
        id INTEGER PRIMARY KEY, subject TEXT NOT NULL, label TEXT NOT NULL, value TEXT NOT NULL,
        actor TEXT NOT NULL, created TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP)""")
    db.execute('CREATE INDEX IF NOT EXISTS sd_display_by_subject ON sd_display_history(subject,id)')


def product_signature(row):
    # The legacy price signature deliberately tolerates added snapshot columns.
    # Display edits must bind to the complete original product, including barcode.
    text=json.dumps([row.get(k,'') for k in order_snapshot.COLUMNS],ensure_ascii=False,separators=(',',':'))
    return hashlib.sha256(text.encode()).hexdigest()


def product_key(row):
    # An SKU can be reused. Different source names/specifications must not share a correction.
    dims = [row.get(k) or '' for k in ('sku','goods_name','spec','barcode')]
    variant = [row.get(k) or '' for k in ('combo_role','combo_sku','combo_name')]
    if any(variant):
        dims.append(variant+[row.get('unit',''),row.get('trade_unit','')])
    if not dims[0]:
        dims.append(row['line_id'])
    return json.dumps(dims, ensure_ascii=False)


def current(db, key):
    row = db.execute('SELECT value FROM sd_display_history WHERE subject=? ORDER BY id DESC LIMIT 1',(key,)).fetchone()
    return json.loads(row[0]) if row else {}


def filenames(db):
    return {**FILENAMES, **current(db, 'files')}


def filename(db, kind, suffix, original):
    base = current(db, 'files').get(kind)
    return (base + suffix) if base and base != FILENAMES[kind] else original


def labels(db, rows):
    cache = {}
    for row in rows:
        key = product_key(row)
        if key not in cache:
            cache[key] = current(db, key)
        entry = cache[key]
        yield dict(name=entry.get('name') or row['goods_name'],spec=entry.get('spec') or row.get('spec',''),
                   barcode=entry.get('barcode') or row.get('barcode',''),modified=bool(entry))


def label(db,row):
    return next(labels(db,[row]))


def _source_identity(row):
    return [row.get(k,'') for k in ('order_no','web_order_no','sku','goods_name','spec','barcode')]


def _source_key(row):
    return 'maintenance-source:' + row['line_id']


def _manual_source(db, row):
    record = current(db, _source_key(row))
    return record.get('values', {}) if record.get('identity') == _source_identity(row) else {}


def _confirmed_client(db, row):
    key = row['line_id']
    priced = db.execute('SELECT payload FROM sd_lines WHERE line_id=?',(key,)).fetchone()
    if priced:
        saved = json.loads(priced[0])
        value = order_snapshot._optional(saved.get('client')) if order_snapshot.source_matches(saved.get('source'),row) else ''
    else:
        reviewed = db.execute('SELECT source_hash,client FROM sd_reviewed_assignments WHERE line_id=?',(key,)).fetchone()
        value = order_snapshot._optional(reviewed[1]) if reviewed and order_snapshot.assignment_matches(row,reviewed[0]) else ''
    return value if value and value != order_snapshot.UNASSIGNED else row.get('source_client','')


def write_source(db, who, data):
    import sales_desk as desk
    import source_calibration
    import jky_goods_brand
    if not source_calibration.enabled() or who.get('ad_scoped'):
        desk._denied()
    if (set(data)-{'_actor'} != {'action','version','line_id','signature','values','reason'}
            or not isinstance(data['values'],dict) or not data['values']
            or set(data['values'])-set(SOURCE_FIELDS)):
        raise ValueError('请核对补录字段')
    values = {k:_text(v,120) for k,v in data['values'].items()}
    reason = _text(data['reason'],200)
    if not reason or any(v in ('待补录','待核对','待核','未知','—','-') for v in values.values()):
        raise ValueError('请填写实际资料及可核对的凭证或业务依据')
    match = desk._source(desk._id(data))
    if not match or data['signature'] != product_signature(match['row']):
        raise ValueError('吉客云原订单已变化，请刷新核对')
    row = match['row']
    if row['status'] in source_calibration.EXCLUDED:
        raise ValueError('取消或退货原单不能补录')
    brand,_,conflict = jky_goods_brand.project(row,jky_goods_brand.cache())
    original = dict(client=_confirmed_client(db,row),brand=brand or conflict,platform=row.get('source_platform'))
    if any(original[k] for k in values):
        raise ValueError('已有原始来源或存在冲突，不能补录覆盖')
    prior = _manual_source(db,row)
    if any(not value and key not in prior for key,value in values.items()):
        raise ValueError('请填写实际资料，或仅清除已补录的字段')
    updated = {k:v for k,v in {**prior, **values}.items() if v}
    if prior==updated:
        raise ValueError('资料没有变化')
    key = _source_key(row)
    record = dict(identity=_source_identity(row), values=updated, reason=reason)
    db.execute('INSERT INTO sd_display_history(subject,label,value,actor) VALUES(?,?,?,?)',
               (key,'来源补录 · '+row['order_no'],desk._json(record),who['name']))
    change=db.execute('INSERT INTO sd_changes(actor,action,payload) VALUES(?,?,?)',
               (who['name'],data['action'],desk._json(dict(subject=key,before=prior,after=updated,reason=reason))))
    return dict(ok=True,version=change.lastrowid)


def read(db, data, *, who=None):
    if set(data)-{'view','q','until','offset','client','profile'} or data.get('profile','') not in ('','known'):
        raise ValueError('无效的订单查询条件')
    page=order_snapshot.page(os.getenv('ERP_JKY_ORDERS_FILE'),q=data.get('q',''),until=data.get('until'),
                             offset=data.get('offset',0),client=data.get('client',''),ledger=db,profile_source=data.get('profile')=='known')
    import jky_goods_brand
    import source_calibration
    local = source_calibration.enabled()
    actor = dict(who) if who else {}
    can_view_cost = local and actor.get('role') == 'admin' and not actor.get('ad_scoped')
    catalog = jky_goods_brand.cache() if local else {}
    evidence = source_calibration.report_rows() if can_view_cost else {}
    import order_export_channels
    channel_labels = order_export_channels.load(os.getenv('ERP_JKY_ORDERS_FILE'), page.get('observed_at')) if local else {}
    for row, display in zip(page['rows'],labels(db,page['rows'])):
        brand, brand_source, brand_conflict = jky_goods_brand.project(row,catalog)
        row['maintenance_source'] = dict(
            client=row.get('client',''), client_source=row.get('client_source',''),
            brand=brand, brand_source=brand_source, brand_conflict=brand_conflict,
            platform=row.get('source_platform',''))
        channel = channel_labels.get(row.get('source_shop_key'))
        if channel:
            row['maintenance_source']['sales_channel'] = channel
        if local:
            source = row['maintenance_source']
            saved = _manual_source(db,row)
            source['manual'] = []
            for k in SOURCE_FIELDS:
                if saved.get(k) and not source.get(k) and not (k=='brand' and brand_conflict):
                    source[k] = saved[k]
                    source['manual'].append(k)
            source['needs_input'] = [k for k in SOURCE_FIELDS
                                     if not source.get(k) and not (k=='brand' and brand_conflict)]
            source['can_fill'] = row.get('status') not in source_calibration.EXCLUDED
        if can_view_cost:
            projected = source_calibration.project(db,row,admin=True,evidence=evidence,catalog=catalog)
            row['maintenance_source']['cost'] = {k:projected[k] for k in
                ('cost_cents','cost_source','cost_state','can_override')}
        row['display']=display
        row['signature']=product_signature(row)
    recent=[]
    for ident,subject,title,actor_name,created,raw in db.execute(
            """SELECT id,subject,label,actor,datetime(created,'+8 hours'),value
                 FROM sd_display_history ORDER BY id DESC LIMIT 15"""):
        values = json.loads(raw)
        if subject.startswith('maintenance-source:'):
            if not local:
                continue
            values = {**values['values'],'reason':values['reason']}
        recent.append(dict(id=ident,label=title,actor=actor_name,created=created,values=values))
    return dict(snapshot=page,filenames=filenames(db),defaults=FILENAMES,recent=recent,can_view_cost=can_view_cost)


def _text(value,limit):
    if not isinstance(value,str) or len(value)>limit or (value and not value.isprintable()):
        raise ValueError('资料包含不可见字符或长度超限')
    return value.strip()


def write(db,who,data):
    import sales_desk as desk
    is_file=data['action']=='file_labels'
    keys = {'line_id','signature'} if not is_file else set()
    if (set(data)-{'_actor'} != keys|{'action','values','version'} or not isinstance(data['values'],dict)
            or set(data['values']) != set(FILENAMES if is_file else PRODUCT_FIELDS)):
        raise ValueError('请重新核对资料字段')
    values = {}
    for k,v in data['values'].items():
        text = _text(v, 50 if is_file else 180)
        if is_file and (not text or re.search(r'[\\/<>:"|?*]',text) or text.startswith('.') or
                        text.endswith('.') or text.lower().endswith(('.csv','.xlsx','.xls'))):
            raise ValueError('请填写文件名，不含路径、特殊字符或扩展名')
        if text:
            values[k] = text
    if is_file:
        key, desc = 'files','下载文件名'
    else:
        source=desk._source(desk._id(data))
        if not source or data['signature']!=product_signature(source['row']):
            raise ValueError('原订单已变化，请重新核对商品')
        row=source['row']
        key=product_key(row)
        desc=(row['sku'] or row['order_no'])+' · '+row['goods_name']
        base=dict(name=row['goods_name'],spec=row.get('spec',''),barcode=row.get('barcode',''))
        values={k:v for k,v in values.items() if v!=base[k]}
    if (filenames(db) if is_file else current(db,key))==values:
        raise ValueError('资料没有变化')
    db.execute('INSERT INTO sd_display_history(subject,label,value,actor) VALUES(?,?,?,?)',
               (key,desc,desk._json(values),who['name']))
    change=db.execute('INSERT INTO sd_changes(actor,action,payload) VALUES(?,?,?)',
               (who['name'],data['action'],desk._json(dict(subject=key,values=values))))
    return dict(ok=True,version=change.lastrowid)


def orders_excel(db, data, version, *, scope=None):
    if not data.get('until') or set(data)-{'view','q','client','until','observed_at','total','revision'}:
        raise ValueError('下载条件不正确')
    rows=order_snapshot.page(os.getenv('ERP_JKY_ORDERS_FILE'),q=data.get('q',''),until=data.get('until'),
                             client=data.get('client',''),ledger=db,limit=20000,scope=scope)
    if (not rows['rows'] or rows['observed_at']!=data.get('observed_at') or
            str(rows['total'])!=data.get('total') or data.get('revision')!=str(version)):
        raise ValueError('订单或资料已更新，请刷新列表后再下载')
    if len(rows['rows'])!=rows['total']:
        raise ValueError('一次最多导出 20000 行，请先按客户或关键词筛选')
    return dict(count=rows['total'],content=base64.b64encode(order_rows_workbook(db, rows['rows'])).decode('ascii'),
                filename=filenames(db)['orders']+'_'+rows['until']+'.xlsx')


def order_rows_workbook(db, rows):
    """One source-verified row projection for interactive and scheduled export."""
    details = (('web_sub_order_no','网店子订单号'), ('status_name','订单状态'), ('goods_type','货品类型'),
               ('category','货品分类'), ('combo_name','组合装名称'), ('combo_sku','组合装货号'),
               ('trade_goods_name','交易商品名'), ('trade_sku','交易货号'), ('trade_spec','交易规格'),
               ('unit','商品单位'), ('trade_unit','交易单位'), ('source_brand','来源品牌'),
               ('source_platform','来源平台'), ('platform_code','平台编码'), ('source_salesperson','销售员'),
               ('warehouse_code','仓库编码'), ('warehouse_name','仓库名称'), ('inventory_warehouse_name','库存仓库'),
               ('spec','吉客云原规格'), ('barcode','吉客云原条码'))
    amounts = (('source_sale_unit_cents','原单销售单价（元）'), ('source_customer_unit_cents','终端单价（元）'),
               ('amount_cents','终端金额（元）'), ('allocated_cents','分摊后金额（元）'))
    header=('客户','订单编号','网店订单号','下单时间','商品名称','规格','条码','SKU','件数',
            '商品销售金额（元）','状态码','吉客云原品名','商品行 ID','来源客户',
            *(label for _,label in (*details,*amounts)))
    def records():
        for row,display in zip(rows,labels(db,rows)):
            amount=row.get('sale_cents')
            yield (row.get('client',''),row['order_no'],row.get('web_order_no',''),row['ordered_at'],
                   display['name'],display['spec'],display['barcode'],row['sku'],row['qty'],
                   amount/100 if amount is not None else None,row['status'],row['goods_name'],row['line_id'],
                   row.get('source_client',''), *(row[k] for k,_ in details),
                   *(row[k]/100 if row[k] is not None else None for k,_ in amounts))
    return jobs.xlsx(header,records())


def sales_line(db, data, rights, scope):
    """Positive projection. Do not copy price rules, notes from pricing, proofs, margin or internal fees."""
    import sales_desk as desk
    key=desk._id(data)
    raw=db.execute('SELECT payload FROM ('+sales_adjustments.effective_sql()+') WHERE line_id=?',(key,)).fetchone()
    stored=json.loads(raw[0]) if raw else None
    if stored:
        states,sources,_=desk._statuses(db,[stored],rights)
        live=sources.get(key)
    else:
        live=desk._source(key)
    if live:
        live['row']['source_salesperson']=scope.owner
    out=dict(live=live,line=None)
    if stored:
        filtered={k:stored[k] for k in ('source','client','brand','sku','platform','sale','tickets')}
        filtered['source']['source_salesperson']=scope.owner
        filtered.update(hold=states[key]['hold'],closed=states[key]['closed'],
                        owner=scope.owner,
                        receivable_confirmed=bool(stored.get('receivable')),
                        receivable_bill=(stored.get('receivable') or {}).get('bill',''))
        totals=desk._totals(stored)
        out.update(line=filtered,totals={k:totals[k] for k in ('gross','net','refund','pending')})
    return out


def safe_meta(result):
    allowed={'line_id','client','invoice_need','need_lock','net','sale','timeline','gross','refund','owner',
             'invoice_kind','status','hold','titles','invoice_request','qty','name','order_no','sku'}
    return {key:[{k:v for k,v in r.items() if k in allowed} for r in result[key]] for key in ('items','unpriced')}
