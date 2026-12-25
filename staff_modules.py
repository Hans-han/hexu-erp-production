"""Additional restrictions on compact ERP staff. Never grant a role capability."""
import json

from access import SALES_MAINTENANCE_ACTIONS

API = '/api/staff/modules'
SALES = ('sales','collection','performance','after','orders_excel','order_assistant','my_products','crosscheck','materials','sales_follow','my_clients','my_quotes','repurchase')
ALL = ('ads', 'trade', 'finance', 'sales', 'collection', 'feishu', 'assistant')


def init(db):
    db.execute("""CREATE TABLE IF NOT EXISTS staff_module_settings(
        user_id INTEGER PRIMARY KEY REFERENCES erp_users(id) ON DELETE CASCADE,
        selection TEXT, revision INTEGER NOT NULL)""")


    db.execute("""CREATE TABLE IF NOT EXISTS staff_sales_modules(
        user_id INTEGER PRIMARY KEY REFERENCES erp_users(id) ON DELETE CASCADE,
        selection TEXT, revision INTEGER NOT NULL)""")


def available(person):
    if person['role']=='sales' and not person['ad_scoped']:
        return list(SALES)
    if person['role'] not in ('viewer', 'operations', 'editor', 'finance') or person['ad_scoped']:
        return []
    return [key for key in ALL if person['role'] != 'viewer' or key not in ('sales', 'collection')]


def attach(db, members):
    settings = {uid: (selection, revision) for uid, selection, revision in
                db.execute("SELECT user_id,selection,revision FROM staff_module_settings")}
    sales_settings = {uid: (selection, revision) for uid, selection, revision in
                      db.execute("SELECT user_id,selection,revision FROM staff_sales_modules")}
    for member in members:
        selected, revision = (sales_settings if member["role"]=="sales" else settings).get(member['user_id'], (None, 0))
        choices = [] if member['reserved'] else available(member)
        member.update(available_modules=choices, module_revision=revision,
                      modules=None if selected is None else json.loads(selected))


def selection(db, who):
    if not who or who['role'] in ('admin', 'customer') or who['ad_scoped']:
        return None
    if who['role'] == 'sales':
        row = db.execute('SELECT selection FROM staff_sales_modules WHERE user_id=?',(who['id'],)).fetchone()
        if not row or row[0] is None:
            return list(SALES)
        chosen = json.loads(row[0])
        return [k for k in SALES if k in chosen]
    row = db.execute('SELECT selection FROM staff_module_settings WHERE user_id=?', (who['id'],)).fetchone()
    if row and row[0] is not None:
        chosen = json.loads(row[0])
        return [key for key in available(who) if key in chosen]


def save(db, data, actor, members):
    import server
    target = next((m for m in members if m['name'] == data.get('username')), None)
    if not target or not target['available_modules'] or actor['id'] == target['user_id']:
        raise server.ResponseError(403, '请选择普通内部员工账号')
    if data.get('version') != target['version']:
        raise ValueError('员工资料版本已变化，请刷新后重试')
    if 'modules' not in data:
        raise ValueError('请选择功能模块或恢复岗位默认')
    chosen = data['modules']
    if target['role']=='sales' and isinstance(chosen,list) and any(k not in SALES for k in chosen):
        raise server.ResponseError(403,'销售岗位不允许开放该功能')
    if chosen is not None:
        if (not isinstance(chosen, list) or not chosen or any(key not in target['available_modules'] for key in chosen)
                or len(chosen) != len(set(chosen))):
            raise ValueError('请至少选择一项岗位允许的功能，且不能重复')
        if chosen == ['ads']:
            raise ValueError('广告台账需与其他模块一起使用，指定客户请设置广告范围')
        if target['role']=='sales' and 'sales' not in chosen:
            raise ValueError('请保留本人销售单')
        chosen = [key for key in target['available_modules'] if key in chosen]
    uid = target['user_id']
    if chosen != target['modules']:
        table = 'staff_sales_modules' if target['role']=='sales' else 'staff_module_settings'
        db.execute(f"""INSERT INTO {table} VALUES(?,?,1)
            ON CONFLICT(user_id) DO UPDATE SET selection=excluded.selection,revision=revision+1""",
            (uid, json.dumps(chosen) if chosen is not None else None))
        db.execute("DELETE FROM erp_sessions WHERE user_id=?", (uid,))
        if chosen is not None and 'feishu' not in chosen:
            # Binding deletion also cancels its scheduled reports by foreign key.
            db.execute("DELETE FROM employee_feishu_links WHERE user_id=?", (uid,))
        elif chosen is not None and 'ads' not in chosen:
            db.execute("DELETE FROM period_subscriptions WHERE user_id=?", (uid,))
        db.execute("INSERT INTO erp_audit(user_id,action,created_at) VALUES(?,?,CURRENT_TIMESTAMP)",
                   (actor['id'], '模块权限 ' + target['name'] + ' ' + (','.join(chosen) if chosen else '默认')))
    return dict(ok=True, modules=chosen)


def trim_role(db, member, role):
    """A job change cannot silently restore modules the administrator excluded."""
    if member['role']=='sales' or role == 'sales' or member['modules'] is None or member['role'] == role or member['ad_scoped']:
        return
    keep = [k for k in available(dict(member, role=role)) if k in member['modules']]
    if not keep or keep == ['ads']:
        raise ValueError('新岗位与当前模块没有交集，请先调整模块权限')
    db.execute("UPDATE staff_module_settings SET selection=?,revision=revision+1 WHERE user_id=?",
               (json.dumps(keep), member['user_id']))


def permits(modules, path, query, data):
    if modules is None or path in ('/api/logout', '/api/integrations'):
        return True
    if path in ('/api/employee/feishu', '/api/report-delivery'):
        return 'feishu' in modules and (path != '/api/report-delivery' or 'ads' in modules)
    if path in ('/api/assistant', '/api/employee/feishu/send'):
        return 'assistant' in modules and (path == '/api/assistant' or 'feishu' in modules)
    if path == '/api/sales-desk':
        if (query.get('pricing') or data.get('pricing') or
                query.get('view') == 'maintenance' or data.get('action') in SALES_MAINTENANCE_ACTIONS
                or data.get('action') in ('tax_export', 'tax_arrange')):
            return 'sales' in modules and 'finance' in modules
        return 'sales' in modules
    if path == '/api/collection-desk':
        return 'collection' in modules
    if path == '/api/trade/orders':
        if ('source' in query and query.get('view') in ('finance','settlement') or
                'source' not in query and query.get('board') != '1' and query.get('snapshot') in ('ar','ap')):
            return 'finance' in modules
        return 'sales' in modules
    if path in ('/api/trade/settlements','/api/trade/payments','/api/trade/refunds',
                '/api/trade/dispatch-reversals','/api/trade/retail-price',
                '/api/ads/advances','/api/ads/repayments','/api/ads/deposits',
                '/api/ads/deposit-adjustments','/api/ads/deposit-applications',
                '/api/ads/confirmations','/api/finance-control','/api/agency-statements',
                '/api/credit','/api/parties','/api/reconcile/post-review') or path.startswith('/api/supplier/'):
        return 'finance' in modules
    if path in ('/api/trade/claims','/api/trade/order-mechanisms','/api/trade/status'):
        return 'sales' in modules
    if path == '/api/trade/overview':
        return {'trade','sales','finance'}.issubset(modules)
    if path.startswith(('/api/trade/','/api/products/')) or path == '/api/stock-refresh':
        return 'trade' in modules
    if path.startswith('/api/ads/') or path in ('/api/rebate-contracts','/api/reconcile','/api/ad-check',
             '/api/ad-readiness','/api/ad-monitor','/api/agency-overview','/api/ui-preview/data/ads'):
        return 'ads' in modules
    if path == '/api/jobs/import':
        return {'stock':'trade','orders':'sales','payments':'finance','refunds':'finance',
                'retail':'finance','accounts':'ads','wallets':'ads','spend':'ads'}.get(data.get('kind')) in modules
    # Legacy aggregates and unclassified endpoints must not bypass a selection.
    return False


def query_allowed(modules, tool):
    if modules is None:
        return True
    required = {'get_stock': ('trade',), 'find_order': ('sales',), 'list_pending_claims': ('sales',),
                'get_settlement': ('finance',), 'get_supplier_bills': ('finance',),
                'get_dispatch_review': ('finance','sales'), 'get_overview': ('trade','sales','finance'),
                'get_ad_report': ('ads',), 'get_rebates': ('ads',), 'get_advances': ('ads','finance')}
    return 'assistant' in modules and tool in required and set(required[tool]).issubset(modules)
