"""Private order work records. Never issues a platform, stock or carrier command."""
import hashlib
import json
import os
from pathlib import Path

import order_snapshot as snap
from qa import local_wms as wms


ACTIONS = {'核对订单','检查库存','跟进售后','核对物流','核对平台'}
SHIPPING = {'自发货管理','订单标发'}
PLANNING = {'运营计划','运营待办'}
FEATURES = SHIPPING | PLANNING | {'订单管理','订单规则'}
OPEN = "status NOT IN ('5010','5020','5030','4122','9090','6000','3010') AND signed_at=''"
ELIGIBLE = """(audit_status='已审核' AND logistics_status='待发货' AND logistics_evidence='current'
               AND trim(carrier)<>'' AND trim(tracking_no)<>'')"""
ORDER_STAGE = f"""CASE WHEN status IN ('1010','1020','1050') THEN audit_status
                   ELSE coalesce(nullif(status_label,''),nullif({snap.LEGACY_STATUS_SQL},''),status) END"""
SHIP_STAGE = "CASE WHEN audit_status IN ('待审核','审核中','待复核') THEN audit_status ELSE logistics_status END"


def project(index, clause, args, *, stage=ORDER_STAGE, limit=100, offset=0):
    """Resolve each action against the complete order, including all its lines."""
    db = index.db
    sql = f"""SELECT order_no,web_order_no,ordered_at,client,warehouse,carrier,tracking_no,
        status code,{stage} status,audit_status,logistics_status,logistics_evidence,logistics_observed_at,
        {ELIGIBLE} candidate FROM tasks{clause} ORDER BY ordered_at DESC,order_no LIMIT ? OFFSET ?"""
    rows = {r['order_no']:dict(r,items=[]) for r in db.execute(sql,(*args,limit,offset))}
    if not rows:
        return rows
    marks = ','.join('?' for _ in rows)
    for raw in db.execute(f'SELECT {index.columns} FROM main.lines WHERE order_no IN ({marks}) ORDER BY order_no,line_id',tuple(rows)):
        line = snap._checked_row(dict(raw))
        item = {k:line[k] for k in ('line_id','goods_name','sku','spec','qty','source_platform','web_order_no','sale_cents')}
        rows[line['order_no']]['items'].append(item)
    stale = snap.is_stale(index.summary['freshness'])
    for row in rows.values():
        items = row['items']
        # Bind decisions without retaining raw tracking numbers, account names or web IDs in a draft.
        evidence = {k:v for k,v in row.items() if k not in ('status','candidate','logistics_observed_at')}
        row['source_ref'] = hashlib.sha256(json.dumps(evidence,sort_keys=True,separators=(',',':')).encode()).hexdigest()
        row['key'] = items[0]['line_id']
        row['platform'] = '、'.join(sorted({i['source_platform'] for i in items if i['source_platform']}))
        row['qty'] = sum(i['qty'] for i in items)
        row['sale'] = sum(i['sale_cents'] for i in items) if all(i['sale_cents'] is not None for i in items) else None
        row['candidate'] = bool(row['candidate']) and not stale
        # Historic logistics can support a follow-up but cannot authorize packing.
        row['packing_hold'] = next((reason for held,reason in (
            (stale,'订单快照过期，需重新同步'),
            (row['audit_status']!='已审核','尚未确认吉客云审核通过'),
            (row['logistics_status']!='待发货','物流状态不是待发货'),
            (row['logistics_evidence']=='historical','仅有历史物流凭据'),
            (row['logistics_evidence']!='current','缺少当前快照的物流凭据')) if held),'')
        row['shipping_hold'] = row['packing_hold'] or ('' if row['candidate'] else '缺承运商或运单号')
    return rows


def _require(condition):
    if not condition:
        raise ValueError('运营记录不符合订单或规则条件')


def _matches(rule, row):
    return ((not rule.get('status') or rule['status']==row['status'])
            and (not rule.get('warehouse') or rule['warehouse']==row['warehouse'])
            and rule.get('order_from','')<=row['ordered_at'][:10]
            and (not rule.get('order_to') or rule['order_to']>=row['ordered_at'][:10]))


def validate_changes(rows, previous):
    """Only new or modified records require fresh evidence. Preserve unrelated older drafts."""
    prior = {r['id']:r for r in previous}
    rules = {r['id']:r for r in rows if r['feature']=='订单规则'}
    bound = []
    seen = set()
    # A rule targets an order, not whichever item currently sorts first.
    # Permit existing duplicates to be followed up or removed, but never added.
    def task_key(r):
        if r.get('feature')=='运营待办' and r.get('rule_id') and r.get('order_no'):
            return r['rule_id'],r['order_no']
    existing = {task_key(r) for r in previous}
    generated = set()
    for r in rows:
        feature,action = r['feature'],r['action']
        if feature not in FEATURES:
            continue
        old = prior.get(r['id'])
        target = task_key(r)
        if target and (not old or task_key(old)!=target):
            _require(target not in existing and target not in generated)
            generated.add(target)
        if r.get('order_no') and feature not in PLANNING:
            key = feature,r['order_no']
            _require(key not in seen)
            seen.add(key)
        if old==r:
            continue
        if feature=='订单规则':
            _require(action in ACTIONS and bool(r.get('warehouse') or r.get('status')))
            _require(not r.get('order_to') or r.get('order_from','')<=r['order_to'])
            _require(not r.get('order_no') and not r.get('rule_id'))
            continue
        if feature in PLANNING:
            _require(action in ACTIONS and r.get('day') and r.get('title','').strip()
                     and r.get('priority') in {'紧急','优先','常规'})
            if not r.get('order_no'):
                _require(not r.get('source_ref') and not r.get('rule_id'))
                continue
            # Following up a previously generated task doesn't re-execute a rule or touch the order.
            if old and all(old.get(k)==r.get(k) for k in ('order_no','feature','code','source_ref','rule_id','action')):
                continue
        elif feature=='订单管理':
            _require(action in ACTIONS and r.get('review') in {'待核对','核对通过','发现差异'})
            _require(r['review']!='发现差异' or r.get('note','').strip())
        elif feature=='自发货管理':
            _require(action in {'待核对发货方式','自发货备货','转仓库核对','备货完成'})
        elif feature=='订单标发':
            _require(action in {'标发预检完成','标发待复核'})
            _require(action!='标发预检完成' or r.get('evidence','').strip())
        _require(r.get('order_no') and r.get('source_ref'))
        bound.append(r)
    if not bound:
        return
    _require(len(bound)<=100)
    path = Path(os.getenv('ERP_JKY_ORDERS_FILE','')).absolute()
    with wms._open(path) as index:
        keys = tuple({r['order_no'] for r in bound})
        marks = ','.join('?' for _ in keys)
        live = project(index,f' WHERE order_no IN ({marks})',keys)
        for entry in bound:
            row = live.get(entry['order_no'])
            _require(row and row['source_ref']==entry['source_ref'] and row['key']==entry['code'])
            if entry.get('rule_id'):
                rule = rules.get(entry['rule_id'])
                _require(entry['feature']=='运营待办' and rule and rule['action']==entry['action'] and _matches(rule,row))
            if entry['action']=='标发预检完成':
                _require(row['candidate'])
            if entry['action'] in ('自发货备货','备货完成'):
                _require(not row['packing_hold'])
        _require(wms._identity(path)==index.identity[0])
