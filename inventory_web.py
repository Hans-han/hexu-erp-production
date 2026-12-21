"""Compact workspace entry point. Only ERP group quantities can change here."""
import re
from urllib.parse import parse_qs

import inventory_allocations as alloc
import inventory_plan as plan
import trade


def _state(db, group):
    hold = plan._active_hold(db, group)
    if hold:
        rows = db.execute("""SELECT sku,SUM(capacity) AS capacity FROM inv_parts
            WHERE group_code=? AND hold_id=? GROUP BY sku ORDER BY sku""", (group, hold['hold_id']))
    else:
        rows = db.execute('SELECT sku,capacity FROM tr_limits WHERE group_code=? ORDER BY sku', (group,))
    items = [dict(r) for r in rows]
    if not hold and items and alloc.installed(db):
        # Existing split plans have a zero single-warehouse ceiling. Report the
        # real confirmed quantities, never silently convert them to single-warehouse.
        split = dict(db.execute("""SELECT sku,SUM(capacity) FROM inv_parts
            WHERE group_code=? AND expires IS NULL GROUP BY sku""", (group,)))
        for item in items:
            item['capacity'] = split.get(item['sku'], item['capacity'])
    return dict(group_code=group, hold=hold, items=items,
                state='held' if hold else 'confirmed' if items else 'idle')


def _review(db, group, items, uid):
    review = plan.preview(db, group, items, actor_id=uid)
    # No order-line evidence tokens, private order fields or unrelated client details.
    for row in review['items']:
        row['overlap'] = [p['group_code'] for p in row['peers'] if p['overlaps']]
        for key in ('peers', 'allocations', 'proofs', 'unresolved'):
            del row[key]
    return review


def run(db, who, method, data, env, guards):
    """The server authenticates the request and owns the transaction and audit record."""
    uid = who['id']
    plan._actor(db, uid, write=True)
    query = env.get('QUERY_STRING', '')
    if method == 'GET':
        raw = parse_qs(query, keep_blank_values=True, max_num_fields=80)
        if set(raw) != {'group_code'} or len(raw['group_code']) != 1:
            raise ValueError('请指定一个团号')
        action = 'status'
    else:
        action = data.get('action')
        fields = {
            'review': {'items'},
            'hold': {'items', 'revision', 'confirmed'},
            'confirm': {'items', 'revision', 'hold_id', 'confirmed'},
            'release': {'hold_id', 'confirmed'},
        }
        if (method != 'POST' or query or not isinstance(action, str) or action not in fields
                or set(data) != fields[action] | {'group_code', 'action', '_actor'}):
            raise ValueError('库存计划操作或字段不正确')
        if action != 'review' and data['confirmed'] is not True:
            raise ValueError('请明确确认本次库存操作')
    group = trade.text_field(data, 'group_code', '团号')
    if not db.execute("SELECT 1 FROM tr_groups WHERE code=?", (group,)).fetchone():
        raise ValueError('团次不存在')
    env['erp.info'] = info = dict(group_code=group, action=action)
    state = _state(db, group)
    if action == 'status':
        return state
    if action == 'release':
        count = plan._release_hold(db, group, data['hold_id'])
        return dict(group_code=group, count=count)
    items = data['items']
    if (not isinstance(items, list) or not items
            or any(not isinstance(r, dict) or set(r) != {'sku', 'capacity'} for r in items)):
        raise ValueError('请按团商品逐行填写 SKU 和计划数量')
    if state['state'] == 'confirmed':
        raise ValueError('该团已有确认配额，请读取最新状态')
    if action == 'review':
        return _review(db, group, items, uid)
    if action == 'confirm' and (not state['hold'] or state['hold']['hold_id'] != data['hold_id']):
        raise ValueError('请核对当前预占，已过期或已释放的预占不能确认')
    if action == 'hold' and state['hold']:
        raise ValueError('已有预占，请先释放或确认')
    revision = data['revision']
    if not isinstance(revision, str) or not re.fullmatch('[0-9a-f]{64}', revision):
        raise ValueError('请重新核对库存')
    info['revision'] = revision
    # Keep the shared lock through SQLite commit, so the upstream snapshot cannot
    # be replaced between the final quantity check and durable ERP allocation.
    guards.enter_context(plan.catalog.snapshot_lock(plan._snapshot_path()))
    alloc.install(db)
    result = {}
    plan._apply(db, group, items, uid, revision, 15 if action == 'hold' else None, result,
                expected_hold=data.get('hold_id'))
    return result
