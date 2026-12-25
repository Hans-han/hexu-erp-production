"""Admin-only account summaries. Never send raw audit details or external IDs."""
from collections import Counter
import os
import collection_desk
import employee_delivery
import employee_feishu
import period_delivery


def _counts(db, who):
    if not db.execute("SELECT 1 FROM cd_events WHERE kind IN ('claim','assign') LIMIT 1").fetchone():
        return Counter()
    rows, source = collection_desk._lines(db, collection_desk._access(who))
    if source['state'] in ('error', 'stale'):
        return None
    if source['state'] != 'ready' and db.execute(
            "SELECT 1 FROM cd_events WHERE item LIKE 'J%' LIMIT 1").fetchone():
        return None
    return Counter(r['owner_id'] for r in rows.values() if r['active'] or r['tracking'])


def _delivery(db, member, link, config, managed):
    """Local diagnostics only. Account administration must never contact the relay."""
    active = bool(member['enabled'])
    uid = member['user_id']
    actor = employee_feishu._employee(db, uid) if active else None
    report_access = bool(actor and period_delivery._can_report(db, actor))
    daily, time, weekly, monthly, binding, app, tenant = link or (0,'',0,0,None,None,None)
    current = not config or (config['app_id'], config['tenant_key']) == (app,tenant)
    options = dict(day=bool(daily), week=bool(weekly), month=bool(monthly),daily_time=time)
    receipts = period_delivery.receipts(db, uid, binding, options) if binding and current and actor else []
    problem = any(row['status'] in ('blocked','unavailable','failed','unknown','closed','changed') for row in receipts)
    if not active:
        label, reason = '已停用', '账号停用后会解除个人绑定并取消订阅。'
    elif not actor:
        label, reason = '不适用', '该账号不能接收个人报表。'
    elif not member.get('unified_admin') and member.get('modules') is not None and 'feishu' not in member['modules']:
        label, reason = '缺少模块权限', '请在模块权限中核对飞书日报。'
    elif not report_access:
        label, reason = '缺少报表权限', '请核对千川报表来源、岗位、广告模块和授权范围。'
    elif os.getenv('ERP_LOCAL_CONTEXT') in ('sample','reports'):
        label, reason = '仅本地演练', '本机不连接企业飞书，不会发出真实消息。'
    elif not config and not managed:
        label, reason = '企业接入待核', '请核对企业应用、回调地址及发布范围。'
    elif not employee_delivery.enabled() or os.getenv('ERP_EMPLOYEE_REPORTS') != '1':
        label, reason = '推送未启用', '请在企业接入页检查机器人及定时推送服务。'
    elif not binding or not current:
        label, reason = '待个人绑定', '员工须在「我的飞书」扫码绑定当前企业应用。'
    elif not receipts:
        label, reason = '未订阅', '请由员工本人选择日报、周报或月报后保存。'
    elif daily and time not in period_delivery.DAY_SLOTS:
        label, reason = '时间异常', '请员工重新选择当天可用的日报推送时间。'
    elif problem:
        label, reason = '回执待核', '请按下方记录核对接入、报表与本人私聊，避免重复发送。'
    else:
        label, reason = '已订阅', '自动检查按个人授权执行，请核实企业接入及本人收件情况。'
    return dict(label=label, reason=reason, receipts=receipts, report_access=report_access,
                alert=problem or (any((daily,weekly,monthly)) and label!='已订阅'),
                weekly=bool(weekly),monthly=bool(monthly))


def attach(db, members, who):
    if who['role'] != 'admin':
        raise ValueError('仅管理员可查看员工概况')
    counts = _counts(db, who)
    managed = os.getenv('ERP_EMPLOYEE_MANAGED') == '1'
    config = None if managed else employee_feishu._config()
    links = {row[0]:tuple(row[1:]) for row in db.execute("""
        SELECT l.user_id,s.daily,s.daily_time,s.weekly,s.monthly,l.binding_id,l.app_id,l.tenant_key
        FROM employee_feishu_links l
        LEFT JOIN period_subscriptions s ON s.user_id=l.user_id AND s.binding_id=l.binding_id""")}
    by_name = {}
    for member in members:
        uid = member['user_id']
        profile = _delivery(db, member, links.get(uid), config, managed)
        daily = bool(uid in links and links[uid][0])
        clock = links[uid][1] if daily else ''
        member['account'] = dict(bound=uid in links, daily=daily, daily_time=clock, delivery=profile,
                                 open_receivables=None if counts is None else counts[uid], history=[])
        by_name[member['name']] = member['account']['history']
    for action, actor, at in db.execute("""
            SELECT a.action,u.name,datetime(a.created_at,'+8 hours')
            FROM erp_audit a LEFT JOIN erp_users u ON a.user_id=u.id
            WHERE substr(a.action,1,instr(a.action,' ')-1) IN
            ('新建账号','重置密码','启用','停用','岗位','显示名','广告客户范围','模块权限','调整销售范围')
            ORDER BY a.id DESC"""):
        label, _, target = action.partition(' ')
        if label in ('岗位','模块权限'):
            target = target.rpartition(' ')[0]
        elif label == '广告客户范围':
            target = target.rpartition(' v')[0]
        elif label == '显示名':
            matches = [name for name in by_name if target.startswith(name+' ')]
            if len(matches) != 1:
                continue
            target = matches[0]
        history = by_name.get(target)
        if history is not None and len(history) < 5:
            history.append(dict(action=label, actor=actor, at=at))
