"""Local-only, provenance-preserving Jackyun order calibration."""
from decimal import Decimal, ROUND_HALF_UP
import json
import jky_goods_brand
import os
import re
import stat

from jky_local_catalog import ROOT

ACTIONS = {
    'source_cost_override': {'line_id', 'signature', 'cost_cents', 'reason'},
    'source_supplier_mapping': {'line_id', 'signature', 'supplier_code', 'brand', 'reason'},
}
EXCLUDED = {'4121','4122','5010','5020','5030'}


def enabled():
    return os.getenv('ERP_LOCAL_CONTEXT') == 'acceptance'


def init(db):
    db.execute("""CREATE TABLE IF NOT EXISTS sd_source_calibration (
        kind TEXT NOT NULL, subject TEXT NOT NULL, payload TEXT NOT NULL,
        PRIMARY KEY(kind,subject))""")


def _encode(value):
    return json.dumps(value, ensure_ascii=False, separators=(',', ':'))


def _load(db, kind, key):
    if not key:
        return None
    hit = db.execute('SELECT payload FROM sd_source_calibration WHERE kind=? AND subject=?', (kind,key)).fetchone()
    return json.loads(hit[0]) if hit else None


def _identity(row):
    return [row.get(k) or '' for k in ('order_no','sku','barcode','spec','warehouse_code','unit','qty')]


def _complete(identity):
    # Some single-spec goods have no display specification. Barcode, SKU and unit still must agree.
    return all(value for i,value in enumerate(identity) if i!=3)


def _mapping(row):
    fields = [row.get(k) for k in ('warehouse_code','sku','barcode','spec','unit')]
    if not all(fields) or row.get('gift') or row.get('combo_role') or row.get('combo_sku'):
        return ''
    return _encode(fields)


def report_rows():
    """No remote/UI access from a web request. Only ingest the local CLI evidence projection."""
    try:
        with os.fdopen(os.open(ROOT/'order_audit.json', os.O_RDONLY|os.O_NOFOLLOW), 'rb') as fp:
            info = os.fstat(fp.fileno())
            if not stat.S_ISREG(info.st_mode) or info.st_uid!=os.geteuid() or info.st_mode&0o077 or info.st_size>250000:
                return {}
            report = json.loads(fp.read(250001))
        if report.get('source')!='direct' or report.get('via') not in ('local-cli','local-api'):
            return {}
        rows, duplicate = {}, set()
        for r in report.get('rows', []):
            key = r.get('line_key')
            if not isinstance(key,str) or not key:
                continue
            if key in rows:
                duplicate.add(key)
            rows[key] = {**r,'audit_at':report.get('time','')}
        return {k:v for k,v in rows.items() if k not in duplicate}
    except (OSError, ValueError, TypeError, AttributeError):
        return {}


def _matched(row, observed):
    target = _identity(row)
    found = [observed.get(k) or '' for k in ('order_no','sku','barcode','spec','warehouse_code','unit','qty')]
    return bool(_complete(target) and row.get('ordered_at')==observed.get('ordered_at')
                and target[:-1]==found[:-1] and _quantity(found[-1])==Decimal(target[-1]))


def _quantity(value):
    return Decimal(str(value)) if re.fullmatch(r'\d{1,12}(?:\.\d{1,12})?',str(value)) else None


def _cost(value):
    if not isinstance(value,str) or not re.fullmatch(r'\d{1,12}(?:\.\d{1,12})?',value):
        return None
    v=Decimal(value)
    return int((v*100).quantize(Decimal('1'),rounding=ROUND_HALF_UP)) if v>0 else None


def _clean(value, limit=120):
    return value if isinstance(value,str) and len(value)<=limit and value==value.strip() and value.isprintable() else ''


def _purchase(row, seen, direct):
    # Only the audited purchase detail, never the supplier quote, stock cost,
    # sales price, invoice or receivable, can produce this independent value.
    link=direct.get('purchase_link')
    if not link:
        if seen.get('purchase_link'):
            return None,'conflict'
        return None,'pending'
    keys={'order_no','line_ref','supplier_code','unit_price','unit','basis','evidence_ref'}
    if (not isinstance(link,dict) or link.keys()!=keys or link['basis']!='CNY_tax_inclusive'
            or not _clean(link['evidence_ref']) or link['unit']!=row.get('unit') or row.get('status') not in ('6000','9090')
            or row.get('gift') or row.get('combo_role') or row.get('combo_sku') or
            (row.get('trade_unit') and row['trade_unit']!=row.get('unit')) or
            any(not isinstance(link[k],str) or not re.fullmatch(r'[A-Za-z0-9._+-]{1,120}',link[k])
                for k in ('order_no','line_ref','supplier_code')) or
            link['supplier_code']!=direct.get('supplier_code') or
            link['unit_price']!=direct.get('supply') or _cost(link['unit_price']) is None):
        return None,'conflict'
    return {**link,'observed_at':_clean(direct.get('audit_at'))},'verified'


def project(db, row, *, admin=False, evidence=None, catalog=None, purchase_flow=False, formal=None):
    if not enabled():
        return None
    key=row['line_id']
    seen=(report_rows() if evidence is None else evidence).get(key,{})
    blocked=row.get('status') in EXCLUDED
    direct=seen if not blocked and _matched(row,seen) else {}
    manual=_load(db,'cost',key) if not blocked else None
    if manual and manual['identity']!=[_identity(row),row.get('ordered_at')]:
        manual=None
    mapping_key=_mapping(row)
    mapping=_load(db,'supplier',mapping_key) if not blocked else None
    cost=_cost(direct.get('cost'))
    state, source = 'missing', '未取到可核对的已核算出库成本'
    if cost is not None:
        state, source = 'verified','吉客云已核算的销售出库明细'
        if manual and manual['cost_cents']!=cost:
            state,source='conflict','吉客云已核算成本与管理员补录不一致，以吉客云值展示，待复核'
    elif manual:
        cost,state,source=manual['cost_cents'],'manual','管理员本地补录'
    elif str(direct.get('finance_status','')).isdigit() and int(direct['finance_status'])<21:
        state,source='unsettled','出库已匹配，吉客云尚未核算'
    elif seen and not direct and not blocked:
        state,source='conflict','原订单或商品规格发生变化，旧成本未沿用'
    upstream=_clean(direct.get('supplier_code'))
    mapped=(mapping or {}).get('supplier_code','')
    supplier=upstream or mapped
    catalog_brand,brand_source,brand_conflict=jky_goods_brand.project(
        row,jky_goods_brand.cache() if catalog is None else catalog)
    direct_brand=_clean(direct.get('source_brand'))
    mapped_brand=(mapping or {}).get('brand','')
    original_brand=_clean(row.get('source_brand')) or direct_brand
    verified_brand=original_brand or catalog_brand
    brand=verified_brand or mapped_brand
    brand_source=('吉客云订单原单' if original_brand else brand_source) or (
        '管理员确认的供货映射' if mapped_brand else '')
    brand_conflict=brand_conflict or bool(verified_brand and mapped_brand and verified_brand!=mapped_brand)
    supplier_conflict=bool(upstream and mapped and upstream!=mapped)
    result=dict(cost_visible=bool(admin),brand=brand, brand_source=brand_source,
                brand_status='conflict' if brand_conflict else ('verified' if brand else 'missing'),
                supplier_code=supplier,supplier_source='关联采购明细' if upstream else ('管理员确认的供货映射' if mapped else ''),
                supplier_status='conflict' if supplier_conflict else ('verified' if supplier else 'missing'),
                supplier_candidates=sorted({v for x in direct.get('supplier_candidates',[]) if (v:=_clean(x))})[:20],
                can_override=bool(admin and not blocked and (cost is None or state=='manual') and _complete(_identity(row))),
                can_map_supplier=bool(admin and not blocked and mapping_key))
    if admin:
        purchase,purchase_state=_purchase(row,seen,direct)
        if purchase_flow:
            import purchase_flow_evidence
            result['purchase_flow']=purchase_flow_evidence.project(ROOT,row,purchase,formal)
        result.update(purchase=purchase,purchase_state=purchase_state,cost_cents=cost,cost_state=state,cost_source=source,
                      cost_exact=direct.get('cost') if state in ('verified','conflict') and cost is not None else None,
                      stock_cost_cents=_cost(direct.get('stock_cost')),
                      stock_cost_as_of=_clean(direct.get('audit_at')),
                      manual={k:manual[k] for k in ('reason','actor','at')} if manual else None)
    return result


def list_costs(db, who, rows):
    who=dict(who) if who else {}
    if not enabled() or who.get('role')!='admin' or who.get('ad_scoped'):
        return
    evidence=report_rows()
    catalog={}
    for row in rows:
        value=project(db,row,admin=True,evidence=evidence,catalog=catalog)
        row['admin_cost']={k:value[k] for k in ('cost_cents','cost_state','stock_cost_cents','stock_cost_as_of')}


def write(db, who, data, version):
    import sales_desk as desk
    if not enabled() or who.get('role')!='admin' or who.get('ad_scoped'):
        desk._denied()
    live=desk._source(desk._id(data))
    if not live or live['signature']!=data.get('signature') or live['row']['status'] in EXCLUDED:
        raise ValueError('原订单已变化或已取消，请重新核对')
    row=live['row']
    reason=desk._text(data,'reason','修正原因',size=200)
    day=row.get('ordered_at','')[:10]
    desk.finance_control.ensure_open_day(db,day)
    previous=project(db,row,admin=True)
    action=data['action']
    if action=='source_cost_override':
        if not previous['can_override']:
            raise ValueError('已有已核算来源、订单资料不全或存在冲突，不能手工覆盖')
        kind, subject = 'cost',row['line_id']
        payload={'identity':[_identity(row),row.get('ordered_at')],'cost_cents':desk._num(data,'cost_cents','核算成本单价',upper=10**12)}
    else:
        if not previous['can_map_supplier']:
            raise ValueError('缺少唯一仓库及规格，不能建立供货映射')
        kind,subject='supplier',_mapping(row)
        payload={'supplier_code':desk._text(data,'supplier_code','供应商编号或名称'),
                 'brand':desk._text(data,'brand','确认品牌') if data.get('brand') else ''}
    payload.update(reason=reason,actor=who['name'],at=db.execute("SELECT datetime('now','+8 hours')").fetchone()[0])
    prior=_load(db,kind,subject)
    db.execute('INSERT INTO sd_source_calibration(kind,subject,payload) VALUES(?,?,?) '
               'ON CONFLICT(kind,subject) DO UPDATE SET payload=excluded.payload',(kind,subject,_encode(payload)))
    db.execute('INSERT INTO sd_changes(actor,action,payload) VALUES(?,?,?)',
               (who['name'],action,_encode({'subject':subject,'before':prior,'after':payload})))
    return dict(ok=True,version=version+1)
