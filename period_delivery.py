"""Private, opt-in reports and single-account balance alerts (Beijing time)."""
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
    db.execute('''CREATE TABLE IF NOT EXISTS daily_excel_subscriptions(
        binding_id TEXT PRIMARY KEY REFERENCES period_subscriptions(binding_id) ON DELETE CASCADE)''')
    # No implicit enrollment for existing subscribers. Revoking a report binding
    # or its module access also revokes its low-balance consent.
    db.execute("""CREATE TABLE IF NOT EXISTS low_balance_subscriptions(
        binding_id TEXT PRIMARY KEY REFERENCES period_subscriptions(binding_id) ON DELETE CASCADE)""")
    db.execute("""CREATE TABLE IF NOT EXISTS low_balance_notices(
        binding_id TEXT NOT NULL REFERENCES employee_feishu_links(binding_id) ON DELETE CASCADE,
        day TEXT NOT NULL, account_digest TEXT NOT NULL, request_id TEXT NOT NULL,
        PRIMARY KEY(binding_id,day,account_digest))""")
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


def _daily_ready(summary, who):
    """Wait for optional inputs only for selected subscribers, without granting access."""
    if summary.get('total_cents') is None:
        return False
    required = {s.strip() for s in os.getenv('ERP_QC_DAILY_REQUIRE','').split(',') if s.strip()}
    users = {s.strip() for s in os.getenv('ERP_QC_DAILY_REQUIRE_USERS','').split(',') if s.strip()}
    if not required or (users and who['name'] not in users):
        return True
    fields = {
        'standard': ('standard_cents','promotion_cents'),
        'full_video': ('full_first_cents','full_quality_cents'),
        'materials': ('promotion_cents','first_cents','quality_cents','overlap_cents'),
        'split': ('grant_cents','non_grant_cents','standard_grant_cents','standard_non_grant_cents'),
    }
    if not required <= fields.keys():
        raise ValueError('日报必备项目设置无效')
    return (summary.get('mismatch_accounts') == 0 and
            all(summary.get(k) is not None for group in required for k in fields[group]))


def _can_report(db, who):
    return (agent_read.report_allowed(who, False)
            and staff_modules.permits(staff_modules.selection(db, who), '/api/report-delivery', {}, {}))


def _can_details(db, who):
    # Aggregate-only report access never authorizes account names or balances.
    return (os.getenv('ERP_LOCAL_CONTEXT') not in ('sample','reports')
            and agent_read.allowed(who, os.getenv('ERP_DEMO') == '1')
            and staff_modules.permits(staff_modules.selection(db, who), '/api/ad-monitor', {}, {}))


def _can_excel(db, who):
    # Only the managed bot implements file upload. A summary grant alone is insufficient.
    return os.getenv('ERP_EMPLOYEE_MANAGED') == '1' and _can_details(db, who)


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
    if kind == 'excel':
        kind = 'day'
    today = when.date()
    due_date = {'day': today, 'week': today - today.weekday() * ONE,
                'month': today.replace(day=1)}[kind]
    end = due_date - ONE
    start = {'day': end, 'week': end - 6*ONE, 'month': end.replace(day=1)}[kind]
    return start.isoformat(), end.isoformat(), due_date


def _report_status(db, uid, binding, kind, daily_time):
    now = _now()
    start, end, due_date = _period(kind, now)
    slot = daily_time if kind in ('day','excel') else DAY_SLOTS[0]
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
        hints = dict(changed='数据已更新，与已发日报不一致，暂缓发送 Excel，请在 ERP 核对。',
                     waiting='昨日日报所需数据尚未报齐，等待下次检查。', unavailable='报表读取异常，请核对数据同步。',
                     blocked='本次未发送，请核对账号、权限、绑定和推送配置。')
        if checked[1] in hints:
            return dict(detail, status=checked[1], message=hints[checked[1]])
    message = f'今天 {slot} 开始检查。' if now.strftime('%H:%M') < slot else '等待定时检查，最晚至 23:45。'
    return dict(detail, status='waiting', message=message)


def _alerts_on(db, binding):
    return bool(db.execute('SELECT 1 FROM low_balance_subscriptions WHERE binding_id=?', (binding,)).fetchone())


def _alert_receipt(db, uid, binding):
    today = _now().date().isoformat()
    check = db.execute("""SELECT checked_at,status FROM employee_report_checks
        WHERE binding_id=? AND kind='low_balance' AND period_start=?""", (binding,today)).fetchone()
    detail = dict(kind='low_balance', day=today, checked_at=check[0] if check else None)
    hints = dict(blocked='检查暂停，请核对账号、广告明细权限和飞书绑定。',
                 unavailable='广告数据读取异常，本次未发送预警。')
    if check and check[1] in hints:
        return dict(detail, status=check[1], message=hints[check[1]])
    # Preserve ambiguous/failed handoffs even if a later batch was accepted.
    rows = db.execute("""SELECT DISTINCT s.request_id,s.status,s.issued FROM low_balance_notices n
        JOIN employee_sends s USING(request_id,binding_id)
        WHERE n.binding_id=? AND n.day=? AND s.user_id=?""", (binding,today,uid))
    statuses = {delivery._status(row)['status'] for row in rows}
    for status in ('unknown','failed','sending','accepted'):
        if status in statuses:
            return dict(detail, status=status, message=delivery.MESSAGES[status])
    msg = ('本次没有可发送的新预警，缺少有效数据的账户会跳过。' if check
           else '等待检查，每天 09:30 至 23:45 每 15 分钟检查一次。')
    return dict(detail, status='waiting', message=msg)


def receipts(db, uid, binding, sub):
    reports = [_report_status(db, uid, binding, kind, sub['daily_time']) for kind in TITLES if sub[kind]]
    if sub['day'] and _excel_on(db, binding):
        report = _report_status(db, uid, binding, 'excel', sub['daily_time'])
        if report['status'] == 'failed':
            report['message'] = 'Excel 未发出，请核对飞书应用的文件上传和机器人发消息权限。'
        reports.append(report)
    if _alerts_on(db, binding):
        reports.append(_alert_receipt(db, uid, binding))
    return reports


def _save_check(db, sub, kind, when, status):
    start = when.date().isoformat() if kind == 'low_balance' else _period(kind, when)[0]
    # A staff member can revoke consent while the bot is processing the request.
    # Never attribute a late response to a new binding. Prioritize delivered receipts.
    db.execute("""INSERT INTO employee_report_checks(binding_id,kind,period_start,checked_at,status)
        SELECT binding_id,?,?,?,? FROM period_subscriptions
        WHERE user_id=? AND binding_id=?
        ON CONFLICT(binding_id,kind) DO UPDATE SET period_start=excluded.period_start,
        checked_at=excluded.checked_at,status=excluded.status
        WHERE period_start<excluded.period_start OR (period_start=excluded.period_start
        AND (excluded.kind='low_balance' OR excluded.status IN ('accepted','failed','unknown') OR
            (checked_at<=excluded.checked_at AND status NOT IN ('accepted','failed','unknown'))))""",
        (kind, start, when.strftime('%Y-%m-%d %H:%M'), status, sub['user_id'], sub['binding_id']))


def _excel_on(db, binding):
    return bool(db.execute('SELECT 1 FROM daily_excel_subscriptions WHERE binding_id=?', (binding,)).fetchone())


def _subscription(db, uid, binding):
    row = db.execute('''SELECT daily,weekly,monthly,revision,daily_time FROM period_subscriptions
                        WHERE user_id=? AND binding_id=?''', (uid, binding)).fetchone()
    d, w, m, v, slot = row or (0, 0, 0, 0, DAY_SLOTS[0])
    return dict(enabled=True, day=bool(d), excel=bool(d) and _excel_on(db, binding), week=bool(w), month=bool(m), revision=v,
                binding=links._digest(binding), daily_time=slot, low_balance=_alerts_on(db, binding))


def handle(db, who, method, data):
    import server
    if method == 'GET' and not _enabled():
        return dict(enabled=False)
    binding = _authorize(db, who)['binding_id']
    uid = who['id']
    status = _subscription(db, uid, binding)
    if method != 'GET' or data:
        # Existing clients may still submit only weekly and monthly choices.
        fields = data.keys() - {'_actor','low_balance','excel'}
        required = {'week', 'month', 'binding', 'revision', 'confirm'}
        if (method != 'POST' or fields not in (required, required | {'day'}, required | {'day','daily_time'})
                or data['confirm'] is not True or type(data['revision']) is not int
                or type(data.get('excel', False)) is not bool
                or (data.get('excel') and data.get('day') is not True)
                or type(data.get('low_balance', False)) is not bool
                or any(type(data[k]) is not bool for k in TITLES.keys() & fields)):
            raise ValueError('请选择本人订阅的报表并确认')
        slot = data.get('daily_time', status['daily_time'])
        if slot not in DAY_SLOTS:
            raise ValueError('请选择北京时间 09:30 至 23:45 的整刻钟')
        if data['revision'] != status['revision'] or data['binding'] != status['binding']:
            raise server.ResponseError(409, '绑定或订阅已变化，请重新核对')
        if data.get('excel') and not _can_excel(db, who):
            raise server.ResponseError(403, 'Excel 明细需要千川账户明细权限和飞书应用接入')
        if data.get('low_balance') and not _can_details(db, who):
            raise server.ResponseError(403, '低余额预警需要千川账户明细权限')
        db.execute('''INSERT INTO period_subscriptions
                (user_id,binding_id,daily,weekly,monthly,revision,changed_at,daily_time) VALUES (?,?,?,?,?,?,?,?)
                ON CONFLICT(user_id) DO UPDATE SET daily=excluded.daily,weekly=excluded.weekly,
                monthly=excluded.monthly,revision=excluded.revision,changed_at=excluded.changed_at,
                daily_time=excluded.daily_time''',
                   (uid, binding, data.get('day', status['day']), data['week'], data['month'],
                    data['revision']+1, _now().isoformat(), slot))
        if data.get('excel'):
            db.execute('INSERT OR IGNORE INTO daily_excel_subscriptions VALUES(?)', (binding,))
        elif data.get('excel') is False or data.get('day') is False:
            db.execute('DELETE FROM daily_excel_subscriptions WHERE binding_id=?', (binding,))
        if 'low_balance' in data:
            if data['low_balance']:
                db.execute('INSERT OR IGNORE INTO low_balance_subscriptions VALUES(?)', (binding,))
            else:
                db.execute('DELETE FROM low_balance_subscriptions WHERE binding_id=?', (binding,))
        status = _subscription(db, uid, binding)
    status['excel_available'] = _can_excel(db, who)
    status['low_balance_available'] = _can_details(db, who)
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


def card(s, *, legacy_day_comparison=False):
    daily = s['kind'] == 'day'
    full = s['total_cents'] is not None
    amounts = [('total_cents', '全域合计'), ('grant_cents', '全域赠款'), ('non_grant_cents', '全域非赠款')]
    metrics = [['账户数', s['accounts']]]
    source = s['start'] + ' 至 ' + s['end']
    note = ''
    if daily:
        source = s['start'] + ' · 北京时间'
        metrics += [['全域有消耗', s['active_accounts']], ['归属待核', s['mismatch_accounts']]]
        if legacy_day_comparison:  # Compare an existing receipt; never used for new sends.
            amounts += [('previous_cents', '前日全域'), ('diff_cents', '较前日增减')]
            if s['diff_cents'] is None:
                note = '前日数据或账户归属不具可比性，暂不计算差额。'
    else:
        metrics.insert(0, ['已报天数', f"{s['reported_days']}/{s['days']}"])
        if not full:
            amounts.append(('known_cents', '全域已报小计'))
            note = '本期数据不完整，已报小计仅供核对。'
    metrics.append(['全域分项异常户数', s['split_issue_accounts']])
    amounts += [('standard_cents', '标准推广'), ('standard_grant_cents', '标准赠款'),
                ('standard_non_grant_cents', '标准非赠款')]
    total = s.get('promotion_cents')
    metrics.append(['推广总消耗', delivery._cell(total, 'cents')])
    for key, label in (('first','首发素材'), ('quality','优质素材')):
        bps = s.get(key+'_bps')
        pct = '无消耗' if total == 0 else '占比待核' if bps is None else f'{bps//100}.{bps%100:02d}%'
        amounts.append((key+'_cents', label+' · '+pct))
    if s.get('first_cents') is None and s.get('full_first_cents') is not None:
        note += ('仅全域可核对，首发 '+delivery._cell(s['full_first_cents'], 'cents')+
                 '，优质 '+delivery._cell(s['full_quality_cents'], 'cents')+'。')
    return dict(title=TITLES[s['kind']], period_report=True, source=source, query=dict(offset=0),
                metrics=metrics, rows=[dict(item=label, amount=s.get(k)) for k, label in amounts],
                columns=[dict(key='item', label='指标' if daily and not legacy_day_comparison else '项目', type='text'),
                         dict(key='amount', label='金额（元）', type='cents')],
                note=note+'素材占比按标准推广与全域推广的总消耗计算。双标签分别统计，未知不按零元处理。')


def _alert_batch(db, who, binding, day):
    """Reuse the monitor's exact seven-day comparison, freshness and ownership rules."""
    import ad_monitor
    report = ad_monitor.handle(db, who, 'GET', dict(kind='monitor', day=day))
    if report['today'] != day or report['day'] != day:
        raise ValueError('预警仅检查今天的单户余额')
    seen = {row[0] for row in db.execute(
        'SELECT account_digest FROM low_balance_notices WHERE binding_id=? AND day=?', (binding,day))}
    batch = {}
    pending = 0
    for row in report['rows']:
        if row['alert'] is not True:
            continue
        digest = links._digest(str(row['account_id']))
        if digest in seen:
            continue
        if len(batch) < 10:
            batch[digest] = row
        else:
            pending += 1  # Recheck freshness on the next tick before sending the next page.
    if not batch:
        return None
    eid = _event_id(binding, 'low_balance', day + '/' + '/'.join(sorted(batch)))
    # _outbound commits these reservations atomically with its send intent.
    # If the relay times out, never replay an account as part of a different batch.
    db.executemany('INSERT INTO low_balance_notices VALUES(?,?,?,?)',
                   [(binding,day,digest,eid) for digest in batch])
    columns = [('account_id','账户 ID','text'), ('name','广告账户','text'),
               ('balance_cents','单户余额','cents'), ('avg_cents','近七日日均','cents'),
               ('threshold_cents','两日预警线','cents'), ('observed_at','余额时间','text')]
    note = '单户余额低于近七个完整自然日全域日均消耗的两倍。'
    if pending:
        note += f'另有 {pending} 户，请打开千川账户监控查看全部预警。'
    message = dict(title='千川低余额预警', period_report=True, source=day + ' · 北京时间',
                   query=dict(offset=0), metrics=[['本次预警账户数',len(batch)]],
                   rows=[{key:r[key] for key,_,_ in columns} for r in batch.values()],
                   columns=[dict(key=k,label=label,type=t) for k,label,t in columns],
                   note=note + '请在充值前核对最新余额。')
    return eid, message


def _deliver(db, uid, kind, when, expected_binding=None, daily=None):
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
        return options[kind] and (kind not in ('day','excel') or
                 (options['daily_time'] in DAY_SLOTS and when.strftime('%H:%M') >= options['daily_time']))
    if not requested(sub):
        return
    today = when.date()
    snapshot = None
    if kind == 'low_balance':
        if not _can_details(db, who):
            return 'blocked'
        start = end = today.isoformat()
        batch = _alert_batch(db, who, binding, start)
        if not batch:
            return 'clear'
        eid, message = batch
    else:
        start = _period(kind, when)[0]
        eid = _event_id(binding, kind, start)
        if db.execute('SELECT 1 FROM employee_sends WHERE request_id=?', (eid,)).fetchone():
            return
        if kind == 'excel':
            if not _can_excel(db, who):
                return 'blocked'
            import qc_daily_excel
            snapshot = daily.get('snapshot') if daily is not None else None
            if snapshot is None:
                # A restarted worker (or a newly added attachment) must not silently
                # deliver figures different from the already issued card.
                prior = db.execute('''SELECT fingerprint FROM employee_sends
                    WHERE request_id=? AND binding_id=? AND user_id=?''',
                    (_event_id(binding, 'day', start), binding, uid)).fetchone()
                if not prior:
                    return 'waiting'
                snapshot = ad_monitor._day_snapshot(db, who, today - ONE, when)
                summary = ad_monitor._day_totals(today - ONE, when, snapshot)
                if not _daily_ready(summary, who):
                    return 'waiting'
                hashes = {delivery._fingerprint(delivery.render(card(summary,legacy_day_comparison=legacy)))
                          for legacy in (False,True)}
                if prior[0] not in hashes:
                    return 'changed'
            message = qc_daily_excel.from_snapshot(when, snapshot)
            if message is None:
                return 'waiting'
            end = start
        else:
            if kind == 'day' and daily is not None and sub['excel'] and _can_excel(db, who):
                snapshot = ad_monitor._day_snapshot(db, who, today - ONE, when)
                s = ad_monitor._day_totals(today - ONE, when, snapshot)
            else:
                s = ad_monitor.summary(db, who, kind, today.isoformat())
            if s['start'] != start or s['kind'] != kind:
                raise ValueError('报表周期不一致')
            if kind == 'day' and not _daily_ready(s, who):
                return 'waiting'
            message, end = card(s), s['end']

    def still_subscribed():
        return (_enabled() and _can_report(db, who)
                and (kind != 'excel' or _can_excel(db, who))
                and (kind != 'low_balance' or _can_details(db, who))
                and requested(_subscription(db, uid, binding)))

    if kind == 'excel':
        result = delivery._daily_file(db, who, target, eid, start, message, guard=still_subscribed)
    else:
        result = delivery._outbound(db, who, target, eid, message, guard=still_subscribed)
        if kind == 'day' and daily is not None and snapshot is not None:
            daily['snapshot'] = snapshot
    env = {'PATH_INFO': 'feishu/period', 'erp.info': dict(kind=kind, start=start, end=end)}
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
            db.execute('DELETE FROM low_balance_notices WHERE day<?', ((when.date()-7*ONE).isoformat(),))
        subs = db.execute('''SELECT user_id,binding_id,daily AS day,weekly AS week,monthly AS month,daily_time,
                                    x.binding_id IS NOT NULL AS excel, l.binding_id IS NOT NULL AS low_balance
                             FROM period_subscriptions LEFT JOIN low_balance_subscriptions l USING(binding_id)
                             LEFT JOIN daily_excel_subscriptions x USING(binding_id)
                             WHERE daily OR weekly OR monthly OR l.binding_id IS NOT NULL''').fetchall()
        for sub in subs:
            # One in-memory snapshot per recipient, never persisted or reused across users.
            daily = {} if sub['excel'] else None
            for kind in ['day', 'excel', *kinds[1:], 'low_balance']:
                if not sub[kind] or (kind in ('day','excel') and when.strftime('%H:%M') < sub['daily_time']):
                    continue
                try:
                    with db:
                        status = _deliver(db, sub['user_id'], kind, when, sub['binding_id'], daily)
                        if status and status not in ('blocked','unavailable'):
                            _save_check(db, sub, kind, when, status)
                except server.ResponseError:
                    status = 'blocked'
                except (OSError, ValueError, LookupError):
                    status = 'unavailable'
                if status in ('blocked','unavailable'):
                    with db:
                        _save_check(db, sub, kind, when, status)
                if status and status != 'clear':
                    results[status] = results.get(status, 0) + 1
    return results


if __name__ == '__main__':
    counts = run(_now())
    print('千川报表推送', counts)
    if counts.keys() - {'accepted', 'blocked', 'waiting'}:
        raise SystemExit(1)
