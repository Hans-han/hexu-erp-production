"""HTTP boundary for internal operations. Business validations belong to each desk."""
import os
import re
from urllib.parse import parse_qs

import employee_feishu
import agent_read
from access import can_finance, SALES_MAINTENANCE_ACTIONS

SALES = '/api/sales-desk'
COLLECTION = '/api/collection-desk'
MONITOR = '/api/ad-monitor'
SUBSCRIPTIONS = '/api/report-delivery'
PATHS = frozenset((SALES, COLLECTION, MONITOR, SUBSCRIPTIONS))


def init(db):
    import sales_desk
    import collection_desk
    import ad_monitor
    import period_delivery
    import order_notes
    import platform_fees
    if os.getenv('ERP_LOCAL_CONTEXT') in ('sample','reports'):
        import wechat_intake
        wechat_intake.init(db)
    for mod in (sales_desk, collection_desk, ad_monitor, period_delivery, order_notes, platform_fees):
        with db:
            mod.init(db)


def allowed(who, path, writing=False):
    import server
    if path not in PATHS or not server.internal_workspace(who):
        return False
    shared = who['name'].casefold() == 'preview'
    if not shared and not employee_feishu._personal(who['name']):
        return False
    if who['role'] == 'sales':
        return (path in (SALES,COLLECTION) and not shared and
                (not writing or os.getenv('ERP_DESK_WRITES', 'staff') != 'admin'))
    if path == MONITOR and not agent_read.allowed(who, False):
        return False
    if path == SUBSCRIPTIONS:
        return not shared and agent_read.report_allowed(who, False)
    if writing:
        if (shared and not server.is_unified(who)) or who['role'] == 'viewer':
            return False
        if os.getenv('ERP_DESK_WRITES', 'staff') == 'admin' and who['role'] != 'admin':
            return False
    return who['role'] in ('admin','finance','editor','operations') or agent_read.allowed(who, False)


def run(db, who, path, method, data, env):
    import server
    if not allowed(who, path, method == 'POST'):
        raise server.ResponseError(403, '此岗位未开放该操作')
    raw = env.get('QUERY_STRING','')
    if method == 'POST' and raw:
        raise ValueError('请通过表单提交，不接受网址参数')
    if method == 'GET' and any(len(v) != 1 for v in parse_qs(raw, keep_blank_values=True, max_num_fields=80).values()):
        raise ValueError('查询条件重复')
    # Never log tax IDs, chat evidence, customer instructions, transfer references or raw form fields.
    action = data.get('action')
    if method == 'POST' and isinstance(action,str) and re.fullmatch('[A-Za-z_]{1,40}', action):
        env['erp.info'] = dict(action=action)
    if path == SALES:
        if (data.get('view') == 'maintenance' or action in SALES_MAINTENANCE_ACTIONS) and not can_finance(who['role']):
            raise server.ResponseError(403, '资料维护仅对财务与管理员开放')
        import sales_desk as desk
    elif path == COLLECTION:
        import collection_desk as desk
    elif path == MONITOR:
        import ad_monitor as desk
    else:
        import period_delivery as desk
    try:
        if who['role'] == 'sales':
            if path == COLLECTION:
                if method == 'GET':
                    if data.get('view','') not in ('','reminders'):
                        raise PermissionError
                elif method != 'POST' or action not in ('claim','follow','reminder','cancel_reminder','release'):
                    raise PermissionError
            # The sales handlers have their own restricted views and field projections.
            # Do not attach group costs or run finance / AI side handlers here.
            return desk.handle(db, dict(who), method, data)
        if path == SALES and ((method == 'GET' and data.get('view') == 'order_notes')
                              or (method == 'POST' and action == 'order_note')):
            import order_notes
            return order_notes.handle(db, dict(who), method, data)
        if path == SALES and ((method == 'GET' and data.get('view') == 'platform_fees')
                              or (method == 'POST' and action == 'platform_fees')):
            import platform_fees
            return platform_fees.handle(db, dict(who), method, data)
        if path == SALES and method == 'POST' and action in ('names_match','names_ai'):
            import invoice_name_ai
            return invoice_name_ai.handle(db, who, data, env)
        if path == SALES and ((method == 'GET' and data.get('view') == 'wechat')
                              or (method == 'POST' and str(action).startswith('wechat_'))):
            import wechat_intake
            return wechat_intake.handle(db, who, method, data, env)
        if method == 'POST' and 'submit_for_review' in data:
            import desk_approval
            return desk_approval.submit(db, who, path, data)
        if path == SALES and method == 'GET' and data.get('view') in ('report','line','group'):
            import group_sales
            if data['view']=='group':
                return group_sales.report(db, dict(who), data)
            result = desk.handle(db, dict(who), method, data)
            if result['rights']['edit']:
                group_sales.attach(db, result.get('rows') or ([result['line']] if result.get('line') else []))
            return result
        return desk.handle(db, dict(who), method, data)
    except PermissionError:
        raise server.ResponseError(403,'当前账号没有此项权限') from None
