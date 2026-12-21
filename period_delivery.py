"""Opt-in, private reports for completed Beijing calendar periods."""
import datetime as dt
import os
import uuid
from contextlib import closing

import agent_read
import staff_modules
import employee_delivery as delivery
import employee_feishu as links

CN = dt.timezone(dt.timedelta(hours=8))
TITLES = {'day': '千川消耗日报', 'week': '千川经营周报', 'month': '千川经营月报'}
ONE = dt.timedelta(days=1)
# The production timer ticks every 15 minutes from 09:30 through 23:45 Beijing time.
DAY_SLOTS = tuple(f'{m//60:02d}:{m%60:02d}' for m in range(9*60+30, 24*60, 15))


def init(db):
    db.execute("""CREATE TABLE IF NOT EXISTS period_subscriptions(
        user_id INTEGER PRIMARY KEY, binding_id TEXT NOT NULL UNIQUE
        REFERENCES employee_feishu_links(binding_id) ON DELETE CASCADE,
        weekly INTEGER NOT NULL CHECK(weekly IN (0,1)),
        monthly INTEGER NOT NULL CHECK(monthly IN (0,1)),
        revision INTEGER NOT NULL, changed_at TEXT NOT NULL,
        daily INTEGER NOT NULL DEFAULT 0 CHECK(daily IN (0,1)),
        daily_time TEXT NOT NULL DEFAULT '09:30')""")
    # One latest check per live subscription and frequency, without message content.
    # A monthly receipt must outlive the seven-day deduplication log for private cards.
    db.execute("""CREATE TABLE IF NOT EXISTS employee_report_checks(
        binding_id TEXT NOT NULL REFERENCES employee_feishu_links(binding_id) ON DELETE CASCADE,
        kind TEXT NOT NULL, period_start TEXT NOT NULL, checked_at TEXT NOT NULL,
        status TEXT NOT NULL, PRIMARY KEY(binding_id,kind))""")
    columns = {r[1] for r in db.execute('PRAGMA table_info(period_subscriptions)')}
    if 'daily_time' not in columns:
        db.execute("ALTER TABLE period_subscriptions ADD COLUMN daily_time TEXT NOT NULL DEFAULT '09:30'")
    if 'daily' not in columns:
        db.execute('ALTER TABLE period_subscriptions ADD COLUMN daily INTEGER NOT NULL DEFAULT 0 CHECK(daily IN (0,1))')


def _now():
    return dt.datetime.now(CN)


def _enabled():
    return bool(os.getenv('ERP_EMPLOYEE_REPORTS') == '1' and links._config() and delivery.enabled())


def _can_report(db, who):
    return (agent_read.report_allowed(who, False)
            and staff_modules.permits(staff_modules.selection(db, who), '/api/report-delivery', {}, {}))


def setup(db, who, result, host=""):
    """Report local prerequisites only. A configured relay does not imply delivery."""
    personal = bool(result['eligible'])
    if not personal:
        return dict(personal=False)
    cfg = links._config()
    flags = dict(personal=True, configured=bool(cfg), site=bool(result['enabled']),
                 bot=delivery.enabled(), reports=os.getenv('ERP_EMPLOYEE_REPORTS') == '1',
                 ads=_can_report(db, who))
    if who['role'] == 'admin':
        row = db.execute("SELECT value FROM erp_settings WHERE key='employee_report_check'").fetchone()
        flags['last_check'] = row[0] if row else None
        if links.managed_site(host):
            flags.update(managed=True, company=(cfg or {}).get('company', ''))
    return flags


def _authorize(db, who):
    import server
    if not _enabled() or not _can_report(db, who):
        raise server.ResponseError(403, '千川报表推送尚未启用或当前岗位无权订阅')
    return links.target(db, who)


def _event_id(binding, kind, start):
    return str(uuid.uuid5(uuid.NAMESPACE_URL, 'erp-report/'+binding+'/'+kind+'/'+start))


def _period(kind, when):
    today = when.date()
    due_date = {'day': today, 'week': today - today.weekday() * ONE,
                'month': today.replace(day=1)}[kind]
    end = due_date - ONE
    start = {'day': end, 'week': end - 6*ONE, 'month': end.replace(day=1)}[kind]
    return start.isoformat(), end.isoformat(), due_date


def _report_status(db, uid, binding, kind, daily_time):
    now = _now()
    start, end, due_date = _period(kind, now)
    slot = daily_time if kind == 'day' else DAY_SLOTS[0]
    checked = db.execute("""SELECT checked_at,status FROM employee_report_checks
        WHERE binding_id=? AND kind=? AND period_start=?""", (binding,kind,start)).fetchone()
    detail = dict(kind=kind, day=start, end=end, due=due_date.isoformat(),
                  checked_at=checked[0] if checked else None)
    row = db.execute("""SELECT status,issued FROM employee_sends
                        WHERE request_id=? AND user_id=? AND binding_id=?""",
                     (_event_id(binding, kind, start), uid, binding)).fetchone()
    if row:
        return dict(detail, **delivery._status(row))
    if checked and checked[1] in delivery.MESSAGES:
        return dict(detail, status=checked[1], message=delivery.MESSAGES[checked[1]])
    if now.date() > due_date or now.time() >= dt.time(23,46):
        if not checked:
            change = db.execute('SELECT changed_at FROM period_subscriptions WHERE binding_id=? AND user_id=?',
                                (binding,uid)).fetchone()
            # Settings changed after this period closed. No send was due under these settings.
            try:
                changed_at = dt.datetime.fromisoformat(change[0]) if change else None
            except (ValueError, TypeError):
                changed_at = None
            if changed_at and changed_at.utcoffset() is not None and changed_at >= dt.datetime.combine(
                    due_date, dt.time(23,46), tzinfo=CN):
                return dict(detail, status='waiting', message='当前订阅设置保存于本期检查结束后，等待下期检查。')
        return dict(detail, status='closed', message='本期自动检查已结束，未查到发送回执，请在 ERP 核对。')
    if checked:
        hints = dict(waiting='昨日消耗尚未报齐，等待下次检查。', unavailable='报表读取异常，请核对数据同步。',
                     blocked='本次未发送，请核对账号、权限、绑定和推送配置。')
        if checked[1] in hints:
            return dict(detail, status=checked[1], message=hints[checked[1]])
    message = f'今天 {slot} 开始检查。' if now.strftime('%H:%M') < slot else '等待定时检查，最晚至 23:45。'
    return dict(detail, status='waiting', message=message)


def receipts(db, uid, binding, sub):
    return [_report_status(db, uid, binding, kind, sub['daily_time']) for kind in TITLES if sub[kind]]


def _save_check(db, sub, kind, when, status):
    start = _period(kind, when)[0]
    # A staff member can revoke consent while the bot is processing the request.
    # Never attribute a late response to a new binding. Prioritize delivered receipts.
    db.execute("""INSERT INTO employee_report_checks(binding_id,kind,period_start,checked_at,status)
        SELECT binding_id,?,?,?,? FROM period_subscriptions
        WHERE user_id=? AND binding_id=?
        ON CONFLICT(binding_id,kind) DO UPDATE SET period_start=excluded.period_start,
        checked_at=excluded.checked_at,status=excluded.status
        WHERE period_start<excluded.period_start OR (period_start=excluded.period_start
        AND (excluded.status IN ('accepted','failed','unknown') OR
            (checked_at<=excluded.checked_at AND status NOT IN ('accepted','failed','unknown'))))""",
        (kind, start, when.strftime('%Y-%m-%d %H:%M'), status, sub['user_id'], sub['binding_id']))


def _subscription(db, uid, binding):
    row = db.execute('''SELECT daily,weekly,monthly,revision,daily_time FROM period_subscriptions
                        WHERE user_id=? AND binding_id=?''', (uid, binding)).fetchone()
    d, w, m, v, slot = row or (0, 0, 0, 0, DAY_SLOTS[0])
    return dict(enabled=True, day=bool(d), week=bool(w), month=bool(m), revision=v,
                binding=links._digest(binding), daily_time=slot)


def handle(db, who, method, data):
    import server
    if method == 'GET' and not _enabled():
        return dict(enabled=False)
    binding = _authorize(db, who)['binding_id']
    uid = who['id']
    status = _subscription(db, uid, binding)
    if method != 'GET' or data:
        # Existing clients may still submit only weekly and monthly choices.
        fields = data.keys() - {'_actor'}
        required = {'week', 'month', 'binding', 'revision', 'confirm'}
        if (method != 'POST' or fields not in (required, required | {'day'}, required | {'day','daily_time'})
                or data['confirm'] is not True or type(data['revision']) is not int
                or any(type(data[k]) is not bool for k in TITLES.keys() & fields)):
            raise ValueError('请选择本人订阅的报表并确认')
        slot = data.get('daily_time', status['daily_time'])
        if slot not in DAY_SLOTS:
            raise ValueError('请选择北京时间 09:30 至 23:45 的整刻钟')
        if data['revision'] != status['revision'] or data['binding'] != status['binding']:
            raise server.ResponseError(409, '绑定或订阅已变化，请重新核对')
        db.execute('''INSERT INTO period_subscriptions
                (user_id,binding_id,daily,weekly,monthly,revision,changed_at,daily_time) VALUES (?,?,?,?,?,?,?,?)
                ON CONFLICT(user_id) DO UPDATE SET daily=excluded.daily,weekly=excluded.weekly,
                monthly=excluded.monthly,revision=excluded.revision,changed_at=excluded.changed_at,
                daily_time=excluded.daily_time''',
                   (uid, binding, data.get('day', status['day']), data['week'], data['month'],
                    data['revision']+1, _now().isoformat(), slot))
        status = _subscription(db, uid, binding)
    status['receipts'] = receipts(db, uid, binding, status)
    status['daily_status'] = status['receipts'][0] if status['day'] else None
    return status


def due(now):
    if now.utcoffset() is None:
        raise ValueError('需要带时区的时间')
    when = now.astimezone(CN)
    if not dt.time(9, 30) <= when.time() < dt.time(23, 46):
        return []
    return ['day'] + (['week'] if when.weekday() == 0 else []) + (['month'] if when.day == 1 else [])


def card(s):
    daily = s['kind'] == 'day'
    full = s['total_cents'] is not None
    amounts = [('total_cents', '全域合计')]
    metrics = [['账户数', s['accounts']]]
    source = s['start'] + ' 至 ' + s['end']
    note = ''
    if daily:
        source = s['start'] + ' · 北京时间'
        metrics += [['全域有消耗', s['active_accounts']], ['归属待核', s['mismatch_accounts']]]
        amounts += [('previous_cents', '前日全域'), ('diff_cents', '较前日增减')]
        if s['diff_cents'] is None:
            note = '前日数据或账户归属不具可比性，暂不计算差额。'
    else:
        metrics.insert(0, ['已报天数', f"{s['reported_days']}/{s['days']}"])
        if not full:
            amounts.append(('known_cents', '全域已报小计'))
            note = '本期数据不完整，已报小计仅供核对。'
    metrics.append(['全域分项异常户数', s['split_issue_accounts']])
    amounts += [('non_grant_cents', '全域非赠款'), ('grant_cents', '全域赠款'),
                ('standard_cents', '标准推广'), ('bid_cents', '竞价消耗'), ('bid_grant_cents', '竞价赠款')]
    return dict(title=TITLES[s['kind']], period_report=True, source=source, query=dict(offset=0),
                metrics=metrics, rows=[dict(item=label, amount=s.get(k)) for k, label in amounts],
                columns=[dict(key='item', label='项目', type='text'), dict(key='amount', label='金额（元）', type='cents')],
                note=note+'全域和竞价不可相加，赠款是对应口径的分项。未知不按零元处理。')


def _deliver(db, uid, kind, when, expected_binding=None):
    import ad_monitor
    import audit_log
    db.execute('BEGIN IMMEDIATE')
    who = links._employee(db, uid)
    if not who:
        return
    target = _authorize(db, who)
    binding = target['binding_id']
    if expected_binding is not None and expected_binding != binding:
        return
    sub = _subscription(db, uid, binding)
    def requested(options):
        return options[kind] and (kind != 'day' or
                 (options['daily_time'] in DAY_SLOTS and when.strftime('%H:%M') >= options['daily_time']))
    if not requested(sub):
        return
    today = when.date()
    start = _period(kind, when)[0]
    eid = _event_id(binding, kind, start)
    if db.execute('SELECT 1 FROM employee_sends WHERE request_id=?', (eid,)).fetchone():
        return
    s = ad_monitor.summary(db, who, kind, today.isoformat())
    if s['start'] != start or s['kind'] != kind:
        raise ValueError('报表周期不一致')
    if kind == 'day' and s['total_cents'] is None:
        return 'waiting'

    def still_subscribed():
        return (_enabled() and _can_report(db, who)
                and requested(_subscription(db, uid, binding)))

    result = delivery._outbound(db, who, target, eid, card(s), guard=still_subscribed)
    env = {'PATH_INFO': 'feishu/period', 'erp.info': dict(kind=kind, start=start, end=s['end'])}
    audit_log.identify(env, who['name'])
    audit_log.event(db, env, result['status'])
    return result['status']


def run(now):
    """One durable handoff per binding and period. Late data can arrive during the day."""
    import server
    if not _enabled() or server.demo_mode():
        return {}
    kinds = due(now)
    if not kinds:
        return {}
    when = now.astimezone(CN)
    results = {}
    with closing(server.connect()) as db:
        with db:
            db.execute("""INSERT INTO erp_settings(key,value) VALUES('employee_report_check',?)
                       ON CONFLICT(key) DO UPDATE SET value=excluded.value""",
                       (when.strftime('%Y-%m-%d %H:%M'),))
        subs = db.execute('''SELECT user_id,binding_id,daily AS day,weekly AS week,monthly AS month,daily_time
                             FROM period_subscriptions WHERE daily OR weekly OR monthly''').fetchall()
        for sub in subs:
            for kind in kinds:
                if not sub[kind] or (kind == 'day' and when.strftime('%H:%M') < sub['daily_time']):
                    continue
                try:
                    with db:
                        status = _deliver(db, sub['user_id'], kind, when, sub['binding_id'])
                        if status:
                            _save_check(db, sub, kind, when, status)
                except server.ResponseError:
                    status = 'blocked'
                except (OSError, ValueError, LookupError):
                    status = 'unavailable'
                if status in ('blocked','unavailable'):
                    with db:
                        _save_check(db, sub, kind, when, status)
                if status:
                    results[status] = results.get(status, 0) + 1
    return results


if __name__ == '__main__':
    counts = run(_now())
    print('千川报表推送', counts)
    if counts.keys() - {'accepted', 'blocked', 'waiting'}:
        raise SystemExit(1)
