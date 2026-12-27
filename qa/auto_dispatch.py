"""Local exception queue. A ticket never grants access to an order.

The caller supplies a fresh, complete match run and owns the transaction.
Re-evaluate the entire order's visibility on both reads and acknowledgments.
Only an append-only routing journal is written, never order/finance records.
"""
from collections import defaultdict
from hashlib import sha256
import json

import order_snapshot
import sales_adjustments
import sales_scope
import server
import staff_modules
from qa.auto_owners import valid_owner


REASONS = {
    'assigned': '已匹配个人销售',
    'no_owner': '订单缺少销售负责人',
    'no_account': '负责人未绑定可用个人销售账号',
    'ambiguous': '负责人对应多个销售账号',
    'mixed': '整单归属不一致',
    'stale': '原单归属已变化',
    'platform': '销售无整单平台权限',
    'incomplete': '整单信息不完整',
}


def init(db):
    # executescript would commit the caller's transaction.
    db.execute("""CREATE TABLE IF NOT EXISTS local_dispatch_events(
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        number TEXT NOT NULL, stamp TEXT NOT NULL, reason TEXT NOT NULL,
        holder INTEGER, actor INTEGER NOT NULL,
        progress TEXT NOT NULL CHECK(progress IN ('pending','doing','review','withdrawn')),
        created TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP)""")
    db.execute("""CREATE INDEX IF NOT EXISTS local_dispatch_latest
                  ON local_dispatch_events(number,id)""")


def _staff(db):
    people = defaultdict(list)
    admins = set()
    for member in db.execute("""SELECT u.id, u.name, 0 AS ad_scoped,
            CASE WHEN u.role='admin' THEN 'admin' ELSE j.job END AS role,
            COALESCE(s.revision,0) AS scope_revision,COALESCE(m.revision,0) AS module_revision
        FROM erp_users u LEFT JOIN erp_job_roles j ON j.user_id=u.id
        LEFT JOIN staff_sales_scopes s ON s.user_id=u.id
        LEFT JOIN staff_sales_modules m ON m.user_id=u.id
        WHERE (u.role='admin' OR (u.role='editor' AND j.job='sales'))
            AND NOT EXISTS(SELECT 1 FROM portal_users WHERE user_id=u.id)
            AND NOT EXISTS(SELECT 1 FROM erp_disabled_users WHERE user_id=u.id)
            AND NOT EXISTS(SELECT 1 FROM staff_ad_scopes WHERE user_id=u.id AND restricted=1)
            AND NOT EXISTS(SELECT 1 FROM staff_order_pool WHERE user_id=u.id)"""):
        if server.reserved_staff(member['name']) or not server.employee_feishu._personal(member['name']):
            continue
        if member['role'] == 'admin':
            admins.add(member['id'])
            continue
        if not {'sales', 'crosscheck'}.issubset(staff_modules.selection(db, member) or []):
            continue
        scope = sales_scope.for_user(db, member, orders=True)
        if scope and not scope.pooled:
            people[scope.owner].append((dict(member),scope))
    return admins, people


def _route(order, people, saved, reviews):
    rows = order['lines']
    if not order.get('whole', True) or not rows or not order.get('web_order_no'):
        return 'incomplete', '', {}
    if order.get('seller_changed'):
        return 'stale', '', {}
    owners = set()
    for row in rows:
        if any(row.get(k) != order[k] for k in ('order_no', 'web_order_no', 'ordered_at')):
            return 'incomplete', '', {}
        line = saved.get(row['line_id'])
        if line is not None and not order_snapshot.source_matches(line.get('source'), row):
            return 'stale', '', {}
        owner = ((line or {}).get('attribution') or {}).get('owner') or row.get('source_salesperson')
        if not valid_owner(owner):
            return 'no_owner', '', {}
        owners.add(owner)
    if len(owners) != 1:
        return 'mixed', '', {}
    owner, = owners
    accounts = people.get(owner, [])
    if not accounts:
        return 'no_account', owner, {}
    # A platform grant can only narrow access. An upstream platform string
    # cannot replace the ERP's verified assignment in sales_scope.Scope.
    eligible = [member for member, scope in accounts if all(
        scope.allows(row, saved.get(row['line_id']), reviews.get(row['line_id'])) for row in rows)]
    if not eligible:
        return 'platform', owner, {}
    if len(eligible) > 1:
        return 'ambiguous', owner, {}
    return 'assigned', owner, eligible[0]


def _plan(db, orders, people):
    exceptions = {}
    seen = set()
    keys = []
    for order in orders:
        number = order['order_no']
        if not number or number in seen:
            raise ValueError('订单编号为空或重复，请重新校对')
        seen.add(number)
        if order['state'] == 'exception':
            exceptions[number] = order
            keys.extend(row['line_id'] for row in order['lines'])
    if len(set(keys)) != len(keys) or not all(keys):
        raise ValueError('订单行标识为空或重复，请重新校对')
    saved, reviews = {}, {}
    for offset in range(0,len(keys),400):
        batch = keys[offset:offset+400]
        marks = ','.join('?' * len(batch))
        saved.update((key,json.loads(doc)) for key,doc in db.execute(
            f'SELECT line_id,payload FROM ({sales_adjustments.effective_sql()}) WHERE line_id IN ({marks})',batch))
        reviews.update((r['line_id'],dict(r)) for r in db.execute(
            f'SELECT line_id,platform,source_hash FROM sd_reviewed_assignments WHERE line_id IN ({marks})',batch))

    plan = {}
    for number, order in exceptions.items():
        code, owner, member = _route(order, people, saved, reviews)
        # Stable across pagination/reordering. A changed order, issue,
        # attribution or permission must never inherit old acknowledgments.
        items = [(r['line_id'],[r.get(k) for k in order_snapshot.COLUMNS],
                  (saved.get(r['line_id']) or reviews.get(r['line_id']) or {}).get('platform'))
                 for r in order['lines']]
        values = [number,sorted(items),sorted(order['reasons']),code,owner,member]
        stamp = sha256(json.dumps(values,sort_keys=True,ensure_ascii=False).encode()).hexdigest()
        plan[number] = dict(stamp=stamp,owner=owner,reason_code=code,
                            proposed_user_id=member.get('id'),proposed_account=member.get('name',''))
    return plan


def _active(db):
    if not db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='local_dispatch_events'").fetchone():
        return {}
    return {r['number']:dict(r) for r in db.execute("""SELECT * FROM local_dispatch_events
        WHERE id IN (SELECT max(id) FROM local_dispatch_events GROUP BY number)
        AND progress<>'withdrawn'""")}


def _current(record, route):
    return bool(record and record['stamp'] == route['stamp'] and record['holder'] == route['proposed_user_id'])


def _version(record):
    # Never expose the global event sequence to a salesperson.
    return sha256(f"{record['stamp']}:{record['id']}".encode()).hexdigest()


def _view(route, record):
    live = _current(record, route)
    code = route['reason_code']
    reason = REASONS[code]
    if not live and code == 'assigned':
        reason = '待分配给个人销售'
    return dict(owner=route['owner'],reason_code=code,reason=reason,
                proposed_user_id=route['proposed_user_id'],proposed_account=route['proposed_account'],
                user_id=record['holder'] if live else None,account=route['proposed_account'] if live else '',
                progress=record['progress'] if live else 'pending',
                version=_version(record) if live else '')


def snapshot(db, orders):
    """Admin projection. A sales caller must only receive rows matching user_id."""
    plan = _plan(db, orders, _staff(db)[1])
    active = _active(db)
    return {number:_view(route,active.get(number)) for number,route in plan.items()}


def _log(db, number, route, actor_id, progress):
    event = dict(number=number,stamp=route['stamp'],reason=route['reason_code'],
                 holder=route['proposed_user_id'],actor=actor_id,progress=progress)
    event['id'] = db.execute("""INSERT INTO local_dispatch_events(number,stamp,reason,holder,actor,progress)
        VALUES(:number,:stamp,:reason,:holder,:actor,:progress)""",event).lastrowid
    return event


def reconcile(db, orders, actor_id):
    """Atomically refresh the full window. Never call with a filtered subset."""
    admins, people = _staff(db)
    if not db.in_transaction or type(actor_id) is not int or actor_id not in admins:
        raise PermissionError('仅管理员可执行本机异常分配')
    plan = _plan(db, orders, people)
    active = _active(db)
    for number in active.keys() - plan.keys():
        _log(db,number,dict(stamp=active[number]['stamp'],reason_code='withdrawn',proposed_user_id=None),
             actor_id,'withdrawn')
    for number,route in plan.items():
        if not _current(active.get(number),route):
            active[number] = _log(db,number,route,actor_id,'pending')
    return {number:_view(route,active[number]) for number,route in plan.items()}


def update(db, orders, who, order_no, version, progress):
    """Record follow-up only. Acknowledgments cannot clear a business exception."""
    if not db.in_transaction or type(who['id']) is not int or who['ad_scoped'] or who['role'] not in ('sales','admin'):
        raise PermissionError('无权跟进该订单')
    if progress not in ('doing','review') or not isinstance(order_no,str) or not order_no:
        raise ValueError('请选择订单及有效跟进状态')
    admins, people = _staff(db)
    route = _plan(db,[o for o in orders if o['order_no']==order_no],people).get(order_no)
    record = db.execute('SELECT * FROM local_dispatch_events WHERE number=? ORDER BY id DESC LIMIT 1',
                        (order_no,)).fetchone()
    if (not route or not _current(record,route) or record['holder'] is None
            or (who['role']=='sales' and record['holder']!=who['id'])
            or (who['role']=='admin' and who['id'] not in admins)):
        raise PermissionError('订单或归属已变更，请重新加载个人队列')
    if version != _version(record):
        raise ValueError('跟进进度已更新，请刷新后重试')
    if progress != record['progress']:
        record = _log(db,order_no,route,who['id'],progress)
    return _view(route,record)
