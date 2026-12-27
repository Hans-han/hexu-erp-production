"""Account-level Qianchuan runway, grant evidence and closed calendar reports.

All input dates are Beijing dates. Balances represent a single account only.
The reporting tables are observations, not ledger entries or wallet allocations.
"""
import full_runtime
from access import can_finance
import json
import os
import re
from collections import defaultdict
from datetime import date, datetime, timedelta

import agent_feed
import agent_read
import finance_control
import live_compact_ads
import qc_spend
import trade

ONE = timedelta(days=1)
FRESH = timedelta(hours=4)
BALANCES = """CREATE TABLE IF NOT EXISTS qc_individual_balances(
    account_id TEXT NOT NULL, day TEXT NOT NULL, wallet_id TEXT NOT NULL,
    balance INTEGER NOT NULL, observed_at TEXT NOT NULL, PRIMARY KEY(account_id,day))"""


def init(db):
    db.execute(BALANCES)
    db.execute("""CREATE TABLE IF NOT EXISTS qc_monitor_evidence(
        agent TEXT NOT NULL, account_id TEXT NOT NULL, company_id TEXT NOT NULL,
        day TEXT NOT NULL, kind TEXT NOT NULL, version INTEGER NOT NULL,
        balance INTEGER, observed_at TEXT, cost_cents INTEGER, grant_cents INTEGER,
        standard_cents INTEGER, reference TEXT NOT NULL, actor TEXT NOT NULL, entered_at TEXT NOT NULL,
        PRIMARY KEY(agent,account_id,day,kind,version))""")
    if 'standard_grant_cents' not in {r[1] for r in db.execute('PRAGMA table_info(qc_monitor_evidence)')}:
        db.execute('ALTER TABLE qc_monitor_evidence ADD COLUMN standard_grant_cents INTEGER')
    db.execute("CREATE INDEX IF NOT EXISTS qc_evidence_days ON qc_monitor_evidence(agent,day)")


def record_balance(db, account, row):
    """Called in the same transaction as the validated single-account sync."""
    db.execute(BALANCES)
    db.execute("""INSERT INTO qc_individual_balances VALUES(?,?,?,?,?)
        ON CONFLICT(account_id,day) DO UPDATE SET wallet_id=excluded.wallet_id,
        balance=excluded.balance,observed_at=excluded.observed_at
        WHERE excluded.observed_at >= qc_individual_balances.observed_at""",
        (account, row["date"], row["wallet_id"], row["balance"], row["observed_at"]))


def _now():
    return datetime.now(trade.TZ)


def _load(who, *, aggregate=False):
    allowed = agent_read.report_allowed if aggregate else agent_read.allowed
    if not allowed(who, os.getenv('ERP_DEMO') == '1'):
        raise PermissionError('无权查看代理商日报')
    username = who['name'] if 'name' in who.keys() else who['username']
    reserved = [os.getenv(k, '').strip() for k in ('ERP_MCP_USER','ERP_FEISHU_ERP_USER','ERP_AI_READER')]
    try:
        machines = json.loads(os.getenv('ERP_MCP_USERS') or '{}')
    except ValueError:
        machines = None
    if (not username or username.startswith('agent-') or username in reserved
            or not isinstance(machines, dict) or username in machines):
        raise PermissionError('仅限授权员工')
    feed = agent_read.load()
    if os.environ.get('ERP_REBATE_AGENT_ID', '').strip() and feed.get('agent_id', feed.get('agent')) is None:
        raise ValueError('日报缺少代理商归属')
    live_compact_ads.project(feed)  # Validate dates, identities, unique account-days and safe totals.
    days = {d: list(agent_feed.ownership_rows(rows)) for d, rows in feed['days'].items()}
    return str(feed.get('agent_id') or feed.get('agent') or ''), days


def _editable(who, agency):
    import server
    return bool(agency and can_finance(who['role']) and (server.is_unified(who) or who['name'].casefold() != 'preview'))


def _date(value, now):
    day = date.fromisoformat(trade.date_value(value, '观察日'))
    if day > now.date() or day.year < 2000:
        raise ValueError('请核对日期，不可晚于北京时间今天')
    return day


def _period(day, kind):
    if kind == 'monitor':
        return day - 7 * ONE, day - ONE
    if kind == 'day':
        return day - ONE, day - ONE
    if kind == 'week_current':
        end = day - ONE
        # On Monday there is no closed day in this calendar week.
        return day - day.weekday() * ONE, end
    if kind == 'week':
        monday = day - day.weekday() * ONE
        return monday - 7 * ONE, monday - ONE
    if kind == 'month':
        end = day.replace(day=1) - ONE
        return end.replace(day=1), end
    raise ValueError('未知报表周期')


def _total(values, partial=False):
    known = []
    for v in values:
        if v is None:
            if partial:
                continue
            return None
        known.append(v)
    if not known:
        return None
    result = sum(known)
    if result > agent_feed.MAX_SAFE_INT:
        raise ValueError('合计超出精确范围，请核对数据源')
    return result


def _yuan(s):
    if not isinstance(s, str) or not re.fullmatch(r'(0|[1-9][0-9]{0,10})(\.[0-9]{1,2})?', s):
        raise ValueError('请输入非负金额，最多 2 位小数，单位为元')
    a, _, b = s.partition('.')
    return int(a) * 100 + int(b.ljust(2, '0'))


def _current_items(db, agency, first, last):
    rows = db.execute("""SELECT * FROM qc_monitor_evidence WHERE agent=? AND day BETWEEN ? AND ?
        ORDER BY version""", (agency, first, last))
    return {(r['day'], r['account_id'], r['kind']): dict(r) for r in rows}


def _checked_split(source, data, old, key, now):
    """Verify the complete statement against the current account-day, not just UI checks."""
    if not source['customer'].strip() or data['customer'] != source['customer'].strip():
        raise ValueError('日报客户不一致，请复核当日归属')
    grant, paid, standard, std_grant, std_paid = (_yuan(data[k]) for k in
        ('grant', 'non_grant', 'standard', 'standard_grant', 'standard_non_grant'))
    if grant + paid != source['cost_cents'] or std_grant + std_paid != standard:
        raise ValueError('全域或标准推广分项与各自消耗不平')
    details = _details(source, old, key, now)
    if details['roi2_split_issue'] or details.get('standard_split_issue') or details['obsolete']:
        raise ValueError('旧依据或方舟分项异常，请先逐户复核')
    supplied = (grant, standard, std_grant)
    known = (details['grant_cents'], details['standard_cents'], details['standard_grant_cents'])
    if any(b is not None and a != b for a,b in zip(supplied, known)):
        raise ValueError('与已核对的分项不一致，请先逐户复核')
    if supplied == known:
        raise ValueError('推广分项已经齐全，无需重复登记')
    if details['grant_official']:
        grant = None
    return grant, standard, std_grant


def _write(db, who, data, agency, dates, now, *, checked=False):
    if not _editable(who, agency):
        raise PermissionError('该账号无权补录')
    action = data.get('action')
    if action not in ('balance', 'split'):
        raise ValueError('仅支持登记单账户余额或推广明细')
    fields = {'action', 'account_id', 'day', 'version', 'company_id', 'reference'}
    fields |= {'balance', 'time'} if action == 'balance' else {'grant', 'standard', 'cost_cents'}
    if checked:
        fields |= {'customer', 'non_grant', 'standard_grant', 'standard_non_grant'}
    if data.keys() - {'_actor'} != fields or data.get('_actor', who['name']) != who['name']:
        raise ValueError('补录字段不正确，请重新打开表单')
    day = _date(data['day'], now)
    key = day.isoformat()
    if action == 'split' and day == now.date():
        raise ValueError('推广明细只接受已结束的自然日')
    finance_control.ensure_open_day(db, key)
    reference = trade.text_field(data, 'reference', '方舟凭证或报表编号', 100)
    aid = data['account_id']
    basis = key
    if action == 'balance' and not dates.get(key):
        basis = (day - ONE).isoformat()
    source = next((r for r in dates.get(basis, []) if r['advertiser_id'] == aid), None)
    if (not source or source['company_id'] != data['company_id'] or source['mismatch']
            or (action == 'balance' and day.isoformat() in dates and not dates[key])):
        raise ValueError('该日无可核对的账户归属，请刷新方舟日报')
    old = db.execute("""SELECT * FROM qc_monitor_evidence WHERE
        agent=? AND account_id=? AND day=? AND kind=? ORDER BY version DESC LIMIT 1""",
        (agency, aid, key, action)).fetchone()
    version = old['version'] if old else 0
    if type(data['version']) is not int or version != data['version']:
        raise ValueError('版本已变化，请刷新后重新核对')
    grant = standard = cost = balance = observed = standard_grant = None
    if action == 'balance':
        clock = data['time']
        if not isinstance(clock, str) or not re.fullmatch('[0-2][0-9]:[0-5][0-9]', clock) or int(clock[:2]) > 23:
            raise ValueError('请填写余额实际采集时间')
        moment = datetime.fromisoformat(key + 'T' + clock + ':00+08:00')
        if moment > now:
            raise ValueError('余额采集时刻不能晚于现在')
        if (old and old['company_id'] == source['company_id']
                and moment < datetime.fromisoformat(old['observed_at'])):
            raise ValueError('余额采集时间早于已登记记录，请核对时间或使用更新的余额')
        balance, observed = _yuan(data['balance']), moment.isoformat()
    else:
        cost = source['cost_cents']
        if type(data['cost_cents']) is not int or cost != data['cost_cents']:
            raise ValueError('该日全域消耗缺失或已有更新，请刷新')
        if checked:
            grant, standard, standard_grant = _checked_split(source, data, old, key, now)
        else:
            grant = _yuan(data['grant']) if data['grant'] != '' else None
            standard = _yuan(data['standard']) if data['standard'] != '' else None
            official = _official(source, key, now)
            if ((standard is not None and official.get('standard_split_issue'))
                    or (grant is not None and official['roi2_split_issue'])):
                raise ValueError('推广分项冲突，请先核对同日千川原表')
            if standard is not None and official.get('standard') is not None:
                raise ValueError('该日已有核对通过的标准推广消耗，请勿覆盖')
            if grant is not None and official['grant'] is not None:
                raise ValueError('该日已有核对通过的方舟全域赠款，请刷新后仅补录标准推广')
            if grant is None and standard is None:
                raise ValueError('至少填写一个有依据的推广分项')
            if grant is not None and grant > cost:
                raise ValueError('全域赠款不能超过当日全域总消耗')
            if old and old['company_id'] == source['company_id'] and old['cost_cents'] == cost:
                if old['standard_cents'] == standard:
                    standard_grant = old['standard_grant_cents']
                elif (standard is None and official.get('standard') is not None
                      and old['standard_cents'] == official['standard']):
                    # Editing only the full grant must retain verified manual standard splits.
                    standard, standard_grant = old['standard_cents'], old['standard_grant_cents']
    db.execute("""INSERT INTO qc_monitor_evidence
        VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
        (agency, aid, data['company_id'], key, action, version + 1, balance, observed, cost,
         grant, standard, reference, who['name'], now.isoformat(timespec='seconds'), standard_grant))
    return dict(ok=True, version=version + 1, action=action, day=key, account_id=aid)


def _batch(db, who, data, agency, dates, now):
    if not _editable(who,agency):
        raise PermissionError()
    rows=data.get('rows')
    if (set(data)-{'_actor'}!={'action','rows','confirmed'} or data.get('confirmed') is not True
            or type(rows) is not list or not 1<=len(rows)<=200):
        raise ValueError('请核实 1 至 200 行方舟数据并确认')
    seen=set()
    batch=None
    db.execute('SAVEPOINT monitor_batch')
    try:
        for i,row in enumerate(rows,1):
            if not isinstance(row,dict) or type(row.get('account_id')) is not str or '_actor' in row:
                raise ValueError('第 %d 行格式不正确'%i)
            row=dict(row)
            pair=row.get('action'),row.get('day')
            if row['account_id'] in seen or (batch and batch!=pair):
                raise ValueError('第 %d 行重复或混入其他日期和类型'%i)
            batch=pair
            seen.add(row['account_id'])
            try:
                if row.get('action')=='split' and row.get('version') and row.get('day'):
                    if type(row['day']) is not str:
                        raise ValueError('日期格式无效')
                    prior=db.execute("""SELECT * FROM qc_monitor_evidence WHERE agent=? AND account_id=?
                        AND day=? AND kind='split' ORDER BY version DESC LIMIT 1""",
                        (agency,row['account_id'],row['day'])).fetchone()
                    if not (row.get('grant') or row.get('standard')):
                        raise ValueError('请填写至少一个金额')
                    if prior and prior['company_id']==row.get('company_id') and prior['cost_cents']==row.get('cost_cents'):
                        source=next((r for r in dates.get(row['day'],[]) if r['advertiser_id']==row['account_id']),None)
                        for field in ('standard','grant'):
                            if source and _official(source,row['day'],now).get(field) is not None:
                                continue
                            v=prior[field+'_cents']
                            if row.get(field)=='' and v is not None:
                                row[field]=f'{v//100}.{v%100:02d}'
                checked = row.get('action') == 'check_split'
                if checked:
                    row['action'] = 'split'
                _write(db,who,row,agency,dates,now,checked=checked)
            except ValueError as exc:
                raise ValueError('第 %d 行 · %s'%(i,exc)) from None
    except BaseException:
        db.execute('ROLLBACK TO monitor_batch')
        raise
    finally:
        db.execute('RELEASE monitor_batch')
    return dict(ok=True,count=len(rows),day=batch[1])


def _synced(db, key):
    # Match a live account, an unshared wallet and the exact stored observation.
    # A wallet import or a manual ledger edit cannot become a single-account source.
    sql = """SELECT b.*,a.client FROM qc_individual_balances b JOIN ad_accounts a
        ON a.account_id=b.account_id AND a.wallet_id=b.wallet_id AND a.start_date<=b.day
        AND a.product='巨量千川' JOIN ad_wallets w ON w.date=b.day AND w.wallet_id=b.wallet_id
        AND w.observed_at=b.observed_at AND w.balance=b.balance WHERE b.day=?
        AND NOT EXISTS(SELECT 1 FROM ad_accounts other WHERE other.wallet_id=b.wallet_id
        AND other.start_date<=b.day AND other.account_id!=b.account_id)"""
    return {r['account_id']:dict(r) for r in db.execute(sql, (key,))}


def _balance(meta, evidence, synced, day, now):
    candidates = []
    if evidence and evidence['company_id'] == meta['company_id']:
        candidates.append((evidence, '方舟补录'))
    if synced and synced['client'] == meta['customer']:
        candidates.append((synced, '千川账户余额接口'))
    if not candidates:
        return dict(balance_cents=None, balance_source='', observed_at=None, fresh=False)
    r, source = max(candidates, key=lambda p: (p[0]['observed_at'], p[1] == '千川账户余额接口'))
    moment = datetime.fromisoformat(r['observed_at']).astimezone(trade.TZ)
    usable = moment.date() == day and moment <= now
    fresh = usable and (day != now.date() or now - moment <= FRESH)
    return dict(balance_cents=agent_feed._require_safe_cents(r['balance'], '余额') if usable else None,
                balance_source=source, observed_at=moment.strftime('%Y-%m-%d %H:%M'), fresh=fresh)


def _yesterday(row, day, now):
    values = dict(grant=None, bid_balance_cents=None, monitor_observed_at=None, roi2_split_issue=None)
    if qc_spend.local_fangzhou(row):
        return values
    try:
        observed = datetime.fromisoformat(row.get('monitor_observed_at'))
        if (observed.utcoffset() != timedelta(hours=8) or observed > now
                or (observed.date() - ONE).isoformat() != day):
            return values
    except (ValueError, TypeError, OverflowError):
        return values
    grant, paid = row.get('roi2_grant_cents'), row.get('roi2_non_grant_cents')
    if row.get('roi2_source') == 'qianchuan_daily':
        # A dated pair must never fall back to fixed-yesterday evidence on a date mismatch.
        grant = paid = None
    if row.get('roi2_split_issue') in ('sum_mismatch','daily_mismatch','incomplete'):
        values['roi2_split_issue'] = row['roi2_split_issue']
    elif (type(grant) is int and type(paid) is int and min(grant, paid) >= 0
            and paid + grant == row['cost_cents']):
        values['grant'] = grant
    balance = row.get('bid_balance_cents')
    if type(balance) is int and 0 <= balance <= agent_feed.MAX_SAFE_INT:
        values['bid_balance_cents'] = balance
    if values['grant'] is not None or values['bid_balance_cents'] is not None or values['roi2_split_issue']:
        values['monitor_observed_at'] = observed.isoformat(timespec='seconds')
    return values


def _official(row, day, now):
    values = _yesterday(row, day, now)
    if values['grant'] is not None:
        values['grant_source'] = '方舟昨日全域'
    daily = qc_spend.daily_promotion(row, day)
    if 'grant' in daily:
        values['roi2_split_issue'] = None
    values.update(daily)
    return values


def _details(row, split, day, now):
    if not row:
        return {}
    cost = row['cost_cents']
    bid, bid_grant = row.get('bid_cents'), row.get('bid_grant_cents')
    bill_grant, bill_paid = row.get('bill_grant_mf'), row.get('bill_non_grant_mf')
    if qc_spend.local_fangzhou(row):
        # The local totals-only export cannot validate any older split, bid
        # or wallet observation, even when its amount coincides exactly.
        split = bid = bid_grant = bill_grant = bill_paid = None
    for v in (bid, bid_grant, bill_grant, bill_paid):
        if v is not None:
            agent_feed._require_safe_cents(v, '千川分项金额')
    if bid_grant is not None and (bid is None or bid_grant > bid):
        raise ValueError('竞价赠款与竞价总额不符')
    if row['mismatch'] or None in (bill_grant, bill_paid):
        bill_grant = bill_paid = None
    valid = bool(split and not row['mismatch'] and split['company_id'] == row['company_id']
                 and split['cost_cents'] == cost)
    official = _official(row, day, now)
    grant = official.pop('grant')
    manual = split['grant_cents'] if valid and not official['roi2_split_issue'] else None
    conflict = grant is not None and manual is not None and manual != grant
    grant_official = grant is not None
    source = official.pop('grant_source', '') if grant_official else ('方舟补录' if manual is not None else '')
    if not grant_official:
        grant = manual
    standard = official.pop('standard', None)
    std_grant = official.pop('standard_grant', None)
    std_official = standard is not None
    if valid and not official.get('standard_split_issue'):
        old_total, old_grant = split['standard_cents'], split['standard_grant_cents']
        if not std_official:
            standard, std_grant = old_total, old_grant
        elif old_total is not None:
            if old_total != standard or (None not in (old_grant, std_grant) and old_grant != std_grant):
                conflict = True
            elif std_grant is None:
                std_grant = old_grant
    standard_source = official.pop('standard_source', '') or ('方舟补录' if standard is not None else '')
    return dict(total_cents=cost, bid_cents=bid, bid_grant_cents=bid_grant,
                bid_non_grant_cents=None if bid_grant is None else bid - bid_grant,
                bill_grant_mf=bill_grant, bill_non_grant_mf=bill_paid,
                grant_cents=grant, non_grant_cents=None if grant is None else cost - grant,
                standard_cents=standard, standard_grant_cents=std_grant,
                standard_non_grant_cents=None if std_grant is None else standard - std_grant,
                standard_source=standard_source, standard_official=std_official, grant_official=grant_official,
                owner_mismatch=row['mismatch'],
                obsolete=bool(split and not valid) or conflict, grant_source=source, **official)


FIELDS = ('total_cents', 'bid_cents', 'bid_grant_cents', 'bid_non_grant_cents', 'bill_grant_mf', 'bill_non_grant_mf',
          'grant_cents', 'non_grant_cents', 'standard_cents', 'standard_grant_cents', 'standard_non_grant_cents',
          'promotion_cents', 'first_cents', 'quality_cents', 'overlap_cents', 'full_first_cents', 'full_quality_cents')


def _totals(items):
    return qc_spend.ratios({key:_total(item.get(key) for item in items) for key in FIELDS})


def _ad_row(account_id, history, dates, evidence, now, materials, *, observation=None):
    # A new account may have a verified balance before its first closed report.
    # The observation can identify it, but is never a source of historical spend.
    actual = [h for h in history if h] or [observation]
    owner = actual[-1]
    details = [materials.attach(_details(r, evidence.get((day, account_id, 'split')), day, now), account_id, day)
               for day,r in zip(dates, history)]
    costs = [value.get('total_cents') for value in details]
    parts = _totals(details)
    yesterday = costs[-1]
    previous = costs[-2] if len(costs) >= 2 else None
    complete = sum(v is not None for v in costs)
    pending = {day: amount for day, rec, amount in zip(dates, history, costs) if rec and rec['mismatch']}
    mismatch = any(r['mismatch'] for r in actual)
    changed = len({r['company_id'] for r in actual}) > 1
    # Preserve account source totals. Never compare two owners' daily spend.
    comparable = (None not in (previous, yesterday) and not any(r['mismatch'] for r in history[-2:])
                  and history[-1]['company_id'] == history[-2]['company_id'])
    return dict(account_id=account_id, customer='归属待核' if owner['mismatch'] else owner['customer'],
                company_id=owner['company_id'], pending_days=list(pending), pending_cents=_total(pending.values()),
                name=owner['advertiser_name'], latest=details[-1], yesterday_cents=yesterday,
                previous_cents=previous,
                diff_cents=yesterday - previous if comparable else None,
                mismatch=mismatch, changed=changed,
                obsolete=any(d.get('obsolete') for d in details),
                standard_issues={day:d['standard_split_issue'] for day,d in zip(dates,details)
                                 if d.get('standard_split_issue')},
                split_issues={day:d['roi2_split_issue'] for day,d in zip(dates,details)
                              if d.get('roi2_split_issue')},
                missing=[day for day,cost in zip(dates,costs) if cost is None],
                reported_days=complete, known_cents=_total(costs, partial=True), **parts)


def _runway(row, balance, owner_ok):
    row.update(balance)
    total, cash = row['total_cents'], row['balance_cents']
    row['avg_cents'] = None if total is None else (total + 3) // 7
    row['threshold_cents'] = None if total is None else (total * 2 + 3) // 7
    row['alert'] = None
    if not owner_ok or row['mismatch'] or row['changed']:
        row['avg_cents'] = row['threshold_cents'] = None
        status = '核对归属'
    elif total is None:
        status = '缺日报'
    elif cash is None:
        status = '缺单户余额'
    elif not balance['fresh']:
        status = '余额过期'
    else:
        # Compare the exact rational; display rounding must not shift the warning boundary.
        row['alert'] = cash * 7 < total * 2
        status = '不足两日' if row['alert'] else ('近七日无消耗' if not total else '余额充足')
    row['status'] = status


def _report(db, who, kind, raw_day, *, brief=False):
    now = _now()
    day = _date(raw_day, now)
    start, end = _period(day, kind)
    agency, source = _load(who, aggregate=brief)
    allow = _editable(who, agency)
    days = [(start + i * ONE).isoformat() for i in range((end - start).days + 1)]
    start_key, end_key = start.isoformat(), end.isoformat()
    evidence = (_current_items(db, agency, start_key, day.isoformat() if kind == 'monitor' else end_key)
                if days else {})
    materials = qc_spend.Materials(agency)
    records = defaultdict(dict)
    for d in days:
        for r in source.get(d, []):
            records[r['advertiser_id']][d] = r
    synced = _synced(db, raw_day) if kind == 'monitor' else {}
    current = {r['advertiser_id']:r for r in source.get(raw_day, [])}
    if kind == 'monitor':
        for aid in current:
            records.setdefault(aid, {})
    rows = []
    for aid, history in records.items():
        item = _ad_row(aid, [history.get(d) for d in days], days, evidence, now, materials,
                       observation=current.get(aid))
        if kind == 'monitor':
            if day == now.date() and aid in current:
                observation = current[aid]
                item['today'] = materials.attach(_details(observation, None, raw_day, now), aid, raw_day)
                item['today']['company_id'] = observation['company_id']
            snap = evidence.get((raw_day, aid, 'balance'))
            split = evidence.get((days[-1], aid, 'split'))
            basis = current.get(aid) if raw_day in source else history.get(days[-1])
            owner_ok = bool(basis and not basis['mismatch'] and item['company_id'] == basis['company_id'])
            balance = _balance(item, snap, synced.get(aid), day, now) if owner_ok else dict(
                balance_cents=None, balance_source='', observed_at=None, fresh=False)
            _runway(item, balance, owner_ok or (not basis and not history.get(days[-1])))
            if allow:
                item['editable_balance'] = owner_ok
                item['editable_split'] = bool(history.get(days[-1]) and not history[days[-1]]['mismatch']
                                              and item['yesterday_cents'] is not None)
                item['balance_version'] = snap['version'] if snap else 0
                item['split_version'] = split['version'] if split else 0
                for src, key in ((snap,'balance'), (split,'split')):
                    if src and src['company_id'] == item['company_id']:
                        item[key+'_reference'] = src['reference']
        rows.append(item)
    rows.sort(key=lambda r: (r.get('alert') is not True, -(r['known_cents'] or 0), r['account_id']))
    missing = [d for d in days if not source.get(d)]
    report = dict(kind=kind, start=start_key, end=end_key if days else None, days=len(days),
                  reported_days=len(days)-len(missing), missing_days=missing, accounts=len(rows),
                  complete_accounts=sum(not r['missing'] for r in rows),
                  split_issue_accounts=sum(bool(r['split_issues']) for r in rows),
                  known_accounts=sum(r['known_cents'] is not None for r in rows),
                  known_cents=_total((r['known_cents'] for r in rows), partial=True),
                  **_totals(rows))
    if brief:
        return report
    valid = [d for d in source if d < now.date().isoformat() and source[d]]
    latest = max(valid) if valid else None
    return dict(day=raw_day, today=now.date().isoformat(), latest=latest,
                editable=allow, summary=report, rows=rows)


def _daily_summary(db, who, raw_day):
    """Use yesterday's account set only. The prior day is a comparison, never a fallback."""
    now = _now()
    yesterday = _date(raw_day, now) - ONE
    snapshot = _day_snapshot(db, who, yesterday, now, aggregate=True)
    return _day_totals(yesterday, now, snapshot)


def _day_snapshot(db, who, yesterday, now, *, aggregate=False):
    day = yesterday.isoformat()
    agency, source = _load(who, aggregate=aggregate)
    evidence = _current_items(db, agency, day, day)
    materials = qc_spend.Materials(agency)
    details = {}
    for row in source.get(day, []):
        aid = row['advertiser_id']
        values = _details(row, evidence.get((day, aid, 'split')), day, now)
        details[aid] = materials.attach(values, aid, day)
    return source, details


def _day_totals(yesterday, now, snapshot):
    source, items = snapshot
    day = yesterday.isoformat()
    rows = source.get(day, [])
    details = list(items.values())
    totals = _totals(details)
    total = totals['total_cents']
    complete = sum(d['total_cents'] is not None for d in details)

    # A changed roster or transfer can produce a misleading change in consumption.
    prior = source.get((yesterday - ONE).isoformat(), [])
    previous = None
    if total is not None and len(prior) == len(rows) and not any(r['mismatch'] for r in rows):
        owners = {r['advertiser_id']: r['company_id'] for r in rows}
        if all(not r['mismatch'] and owners.get(r['advertiser_id']) == r['company_id'] for r in prior):
            previous = _total(r.get('cost_cents') for r in prior)

    return dict(kind='day', start=day, end=day, days=1, reported_days=int(bool(rows)),
                missing_days=[] if rows else [day], accounts=len(rows),
                complete_accounts=complete, known_accounts=complete,
                active_customers=len({r['company_id'] for r in rows if r['cost_cents'] and
                                      not r['mismatch'] and r['customer'].strip()}) if total is not None else None,
                active_accounts=sum(d['total_cents'] > 0 for d in details) if total is not None else None,
                mismatch_accounts=sum(r['mismatch'] for r in rows),
                split_issue_accounts=sum(bool(d['roi2_split_issue']) for d in details),
                known_cents=_total((d['total_cents'] for d in details), partial=True),
                previous_cents=previous, diff_cents=total - previous if previous is not None else None,
                **totals)


def summary(db, who, kind, day):
    """Non-identifying totals for an authorized recipient of a closed calendar period."""
    if kind == 'day':
        return _daily_summary(db, who, day)
    if kind not in ('week','month'):
        raise ValueError('仅可汇总昨日、上周或上月')
    return _report(db, who, kind, day, brief=True)


def _business(db, who, data):
    # This projection joins ad and sales evidence. Never add it to ordinary
    # monitoring, summary reports, staff exports or the shared ad-read API.
    if who['role'] != 'admin' or who.get('ad_scoped'):
        raise PermissionError
    import sales_desk
    if not sales_desk._rights(who)['finance']:
        raise PermissionError
    now = _now()
    day = _date(data['day'], now).isoformat()
    company = data['company_id']
    if not isinstance(company,str) or not re.fullmatch('[1-9][0-9]{0,39}', company):
        raise ValueError('请选择广告客户')
    agency, source = _load(who)
    import ad_business
    return ad_business.compare(db, source.get(day, []), agency, day, company, now)


def _full_local_admin(db, who):
    import staff_modules
    return staff_modules.selection(db, who) is None


def handle(db, who, method, data):
    if method == 'GET' and data.get('kind')=='business' and set(data)=={'kind','day','company_id'}:
        return _business(db, dict(who), data)
    if method == 'GET' and not data.keys() - {'day','kind'}:
        kind = data.get('kind', 'monitor')
        if kind in ('day', 'week_current') and not (
            full_runtime.available() and who['role'] == 'admin'
            and not dict(who).get('ad_scoped') and _full_local_admin(db, who)
        ):
            raise PermissionError('该报表仅对管理员开放')
        return _report(db, who, kind, data.get('day', _now().date().isoformat()))
    if method == 'POST':
        agency, dates = _load(who)
        if data.get('action')=='monthly_preview':
            if not _editable(who, agency):
                raise PermissionError
            if data.keys()-{'action','content','_actor'}:
                raise ValueError('月表预览字段无效')
            from qc_workbook import read_book
            return read_book(data.get('content'))
        if data.get('action')=='batch':
            return _batch(db,who,data,agency,dates,_now())
        return _write(db, who, data, agency, dates, _now())
    raise ValueError('无效的千川账户监控请求')
