"""Qianchuan PC video assessment spend. Read-only platform calls; never settlement evidence.

Only the offline worker contacts Ocean Engine. ERP consumers use lookup() with the
corresponding independently validated full-promotion account-day spend in cents.
"""
import argparse
from contextlib import closing
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
import fcntl
from functools import lru_cache
import hashlib
import hmac
import http.client
import json
import os
from pathlib import Path
import re
import stat
import tempfile
import time
from urllib.parse import urlencode

import agent_feed

CN = timezone(timedelta(hours=8))
HOST = 'api.oceanengine.com'
PLANS = '/open_api/v1.0/qianchuan/uni_promotion/list/'
MATERIAL = '/open_api/v1.0/qianchuan/uni_promotion/ad/material/get/'
FIRST = 'FIRST_PUBLISH_MATERIAL'
QUALITY = 'HIGH_QUALITY_MATERIAL'
PAGE = 100
BATCH = 50
MAX_ACCOUNTS = 200
BACKFILL_WINDOW_DAYS = 7
MAX_BACKFILL = 2
MAX_REPLY = 8 * 1024 * 1024
MAX_FILE = 32 * 1024 * 1024
AMOUNTS = ('full_cents', 'first_cents', 'quality_cents', 'overlap_cents')


def _check(valid, reason='千川素材数据格式异常'):
    if not valid:
        raise ValueError(reason)


def _id(value):
    _check(type(value) in (int, str) and re.fullmatch('[1-9][0-9]{0,29}', str(value)))
    return str(value)


def _yuan(value):
    _check(type(value) in (int, str, Decimal) and re.fullmatch(r'[0-9]{1,14}(?:\.[0-9]{1,2}0*)?', str(value)),
           '素材或计划消耗缺失、负数或精度异常')
    return agent_feed._require_safe_cents(int(Decimal(value)*100), '消耗')


def _unique(pairs):
    obj = dict(pairs)
    _check(len(obj) == len(pairs), '重复字段')
    return obj


def _encode(obj):
    return json.dumps(obj, sort_keys=True, separators=(',', ':'), allow_nan=False).encode('ascii')


def _get(endpoint, params):
    _check(endpoint in (PLANS, MATERIAL))
    token = os.environ.get('ERP_QC_MATERIAL_TOKEN', '')
    _check(re.fullmatch('[!-~]{1,5000}', token), '未配置素材授权')
    query = urlencode({k: _encode(v) if isinstance(v, (dict, list)) else v for k, v in params.items()})
    with closing(http.client.HTTPSConnection(HOST, timeout=15)) as conn:
        conn.request('GET', endpoint+'?'+query, headers={'Access-Token':token, 'Accept-Encoding':'identity'})
        with closing(conn.getresponse()) as reply:
            _check(reply.status == 200, '素材接口未成功响应，请核对授权')
            raw = reply.read(MAX_REPLY + 1)
            _check(len(raw) <= MAX_REPLY, '素材响应过大')
    return json.loads(raw, object_pairs_hook=_unique, parse_float=Decimal)


def _pages(get, endpoint, params, name):
    """Require a stable explicit page count, total row count and every requested page."""
    page = 1
    expected = None
    while True:
        reply = get(endpoint, dict(params, page=page, page_size=PAGE))
        _check(isinstance(reply,dict) and type(reply.get('code')) is int and reply['code'] == 0,
               '千川拒绝此次查询，请核对账户权限、参数与配额')
        data = reply['data']
        meta, rows = data['page_info'], data[name]
        count, pages = meta['total_number'], meta['total_page']
        _check(all(type(x) is int for x in (meta['page'], meta['page_size'], count, pages))
               and meta['page'] == page and meta['page_size'] == PAGE and 0 <= count <= 100000
               and (pages == (count + PAGE - 1) // PAGE or (count == 0 and pages == 1))
               and (expected is None or expected == count) and isinstance(rows, list)
               and len(rows) == min(PAGE, count - (page-1)*PAGE), '素材或计划分页不完整')
        expected = count
        for item in rows:
            _check(isinstance(item, dict))
            if 'advertiser_id' in item:
                _check(_id(item['advertiser_id']) == str(params['advertiser_id']))
            yield item
        if page >= pages:
            return
        page += 1


def _plans(get, aid, day, full):
    # The default bid strategy and default status omit eligible historical spend.
    plans = {}
    for goal in ('VIDEO_PROM_GOODS','LIVE_PROM_GOODS'):
        for strategy in ('SMART_BID_CUSTOM','SMART_BID_CONSERVATIVE'):
            filt = dict(smart_bid_type=strategy)
            if goal == 'VIDEO_PROM_GOODS':
                filt.update(status='ALL_INCLUDE_DELETED', having_cost='YES')
            args = dict(advertiser_id=int(aid), marketing_goal=goal, filtering=filt,
                        start_time=day+' 00:00:00', end_time=day+' 23:59:59', fields=['stat_cost'])
            for entry in _pages(get, PLANS, args, 'ad_list'):
                info = entry['ad_info']
                plan = _id(info['id'])
                _check(info.get('marketing_goal',goal)==goal and plan not in plans, '计划重复或归属不一致')
                plans[plan] = _yuan(entry['stats_info']['stat_cost'])
    _check(plans and sum(plans.values()) == full, '计划缺失或合计与当日全域消耗不一致')
    return plans


def _videos(get, aid, plan, day, tag):
    args = dict(advertiser_id=int(aid), ad_id=int(plan), fields=['stat_cost_for_roi2'],
                filtering=dict(start_date=day, end_date=day, material_type='VIDEO', material_status='ALL',
                               material_select_type='ALL', analysis_type=[tag]))
    amounts = {}
    for entry in _pages(get, MATERIAL, args, 'ad_material_infos'):
        info = entry['material_info']
        _check(info['material_type']=='VIDEO' and _id(entry.get('ad_id', plan)) == plan)
        mid = _id(info['video_material']['material_id'])
        _check(mid not in amounts, '同一计划下出现重复素材')
        amounts[mid] = _yuan(entry['stats_info']['stat_cost_for_roi2'])
    return amounts


def _account(get, aid, day, full):
    plans = _plans(get, aid, day, full)
    first = quality = overlap = 0
    for plan, cost in plans.items():
        if not cost:
            continue
        a = _videos(get, aid, plan, day, FIRST)
        b = _videos(get, aid, plan, day, QUALITY)
        common = a.keys() & b.keys()
        _check(all(a[key] == b[key] for key in common), '同一视频在两次查询中的消耗不一致')
        f, q, both = sum(a.values()), sum(b.values()), sum(a[k] for k in common)
        _check(f + q - both <= cost, '两类素材去重后超出计划消耗')
        first += f
        quality += q
        overlap += both
    return dict(full_cents=full, first_cents=first, quality_cents=quality, overlap_cents=overlap,
                plans=len(plans))


def _controls(cfg, day, feed):
    _check(date.fromisoformat(agent_feed._validate_day(day)) < datetime.now(CN).date(), '仅支持已结束自然日')
    _check(isinstance(cfg,dict) and set(cfg)-{'require_all'}=={'agent_id','advertiser_ids','max_requests'}
           and type(cfg.get('require_all',False)) is bool, '请核对采集配置')
    agent, accounts, budget = cfg['agent_id'], cfg['advertiser_ids'], cfg['max_requests']
    _check(_id(agent)==agent and agent==_id(feed.get('agent_id',feed.get('agent')))
           and agent==os.environ.get('ERP_REBATE_AGENT_ID','').strip(), '代理商与日报归属不符')
    _check(isinstance(accounts,list) and 1 <= len(accounts) <= MAX_ACCOUNTS and all(_id(a)==a for a in accounts)
           and len(set(accounts)) == len(accounts), '请指定不重复的投放账户')
    _check(type(budget) is int and 4*len(accounts)<=budget<=2000, '请求上限无效')
    totals, scope = {}, set(accounts)
    for row in feed['days'].get(day, []):
        aid = _id(row['advertiser_id'])
        if aid in scope:
            _check(aid not in totals and row['mismatch'] is False, '日报账户重复或归属待核')
            totals[aid] = agent_feed._require_safe_cents(row['cost_cents'], '当日全域消耗')
        elif cfg.get('require_all'):
            raise ValueError('素材授权清单未覆盖全部日报账户')
    _check(len(totals)==len(accounts), '指定账户缺少同日全域消耗')
    return {aid:totals[aid] for aid in accounts if totals[aid]}


def _meter(budget, get):
    """One cap over all pages, batches and days, including an optional backfill."""
    calls = 0
    def limited(endpoint, params):
        nonlocal calls
        _check(calls < budget, '已达到请求上限，未发布部分结果')
        if calls and get is None:
            time.sleep(0.2)
        calls += 1
        return (get or _get)(endpoint, params)
    return limited, lambda: calls


def _collect_batches(day, totals, limited):
    rows = {}
    accounts = list(totals)
    for start in range(0,len(accounts),BATCH):
        for aid in accounts[start:start+BATCH]:
            row = _account(limited, aid, day, totals[aid])
            _valid_row(row)
            _check(row['full_cents'] == totals[aid], '采集金额与当日全域不符')
            rows[aid] = row
    _check(rows.keys()==totals.keys(), '采集范围不完整')
    return rows


def collect(cfg, day, feed, *, get=None):
    """Collect only explicitly listed accounts. Zero spend never implies verified plans."""
    totals = _controls(cfg, day, feed)
    limited, _ = _meter(cfg['max_requests'], get)
    return _collect_batches(day, totals, limited)


def _valid_row(row):
    _check(isinstance(row,dict) and set(row)==set(AMOUNTS)|{'plans'} and type(row['plans']) is int
           and 1 <= row['plans'] <= 400000)
    full, first, quality, both = (agent_feed._require_safe_cents(row[k], k) for k in AMOUNTS)
    _check(both <= min(first,quality) and first + quality - both <= full)


def _path():
    value = os.getenv('ERP_QC_MATERIAL_FILE','').strip()
    _check(os.path.isabs(value), '请配置素材快照绝对路径')
    return Path(value)


def _stamp(path):
    st = path.lstat()
    _check(stat.S_ISREG(st.st_mode) and 0 < st.st_size <= MAX_FILE)
    return st.st_ino, st.st_mtime_ns, st.st_ctime_ns, st.st_size


@lru_cache(maxsize=1)
def _read(path, stamp):
    with os.fdopen(os.open(path, os.O_RDONLY|os.O_NOFOLLOW|os.O_NONBLOCK), 'rb') as stream:
        raw = stream.read(MAX_FILE+1)
    _check(len(raw)==stamp[-1] and _stamp(path)==stamp)
    body = json.loads(raw, object_pairs_hook=_unique)
    _check(isinstance(body,dict) and set(body)=={'version','agent_id','days','integrity'})
    digest = body.pop('integrity')
    _check(isinstance(digest,str) and hmac.compare_digest(hashlib.sha256(_encode(body)).hexdigest(),digest))
    _check(type(body['version']) is int and body['version']==1 and _id(body['agent_id'])==body['agent_id'])
    days = body['days']
    _check(isinstance(days,dict) and days)
    for day, accounts in days.items():
        agent_feed._validate_day(day)
        _check(isinstance(accounts,dict) and accounts)
        for aid,row in accounts.items():
            _id(aid)
            _valid_row(row)
    return body


def lookup(agency, day, advertiser_id, full_cents):
    """Fail closed on missing/partial/unmatched observations. No API calls or row-level disclosure."""
    try:
        path = _path()
        agent = _id(agency)
        configured = os.environ.get('ERP_REBATE_AGENT_ID','').strip()
        if configured and configured != agent:
            return None
        body = _read(path, _stamp(path))
        row = body['days'][day][_id(advertiser_id)]
        if agent != body['agent_id'] or type(full_cents) is not int or full_cents != row['full_cents']:
            return None
        return {k:row[k] for k in AMOUNTS[1:]}
    except (ValueError, TypeError, LookupError, OSError, RecursionError, OverflowError):
        return None


def publish(agent, day, rows):
    """Atomic upsert by agent / date / advertiser. No credentials or material identifiers persist."""
    path = _path()
    _check(_id(agent)==agent and isinstance(rows,dict) and rows)
    agent_feed._validate_day(day)
    for aid,row in rows.items():
        _check(_id(aid)==aid)
        _valid_row(row)
    with os.fdopen(os.open(str(path)+'.lock',os.O_CREAT|os.O_WRONLY|os.O_NOFOLLOW,0o600),'wb') as lock:
        fcntl.flock(lock,fcntl.LOCK_EX)
        days = {}
        if os.path.lexists(path):
            old = _read(path,_stamp(path))
            _check(old['agent_id']==agent,'不可混用代理商快照')
            days.update(old['days'])
        days[day] = {**days.get(day,{}), **rows}
        body = dict(version=1, agent_id=agent, days=days)
        body['integrity'] = hashlib.sha256(_encode(body)).hexdigest()
        raw = _encode(body)
        _check(len(raw)<=MAX_FILE, '快照达到大小上限')
        with tempfile.NamedTemporaryFile(dir=path.parent,delete=False) as tmp:
            try:
                tmp.write(raw)
                tmp.flush()
                os.fchmod(tmp.fileno(),0o640)
                os.fsync(tmp.fileno())
                os.replace(tmp.name,path)
            finally:
                Path(tmp.name).unlink(missing_ok=True)


def run_schedule(cfg, feed, *, day=None, backfill_from=None, enabled=False, missing_only=False, get=None):
    """A plan is offline by default. Publish once per verified day, never per batch."""
    _check(type(enabled) is bool and not (day and backfill_from), '指定日期与补采模式不可混用')
    target = day if day is not None else (datetime.now(CN).date()-timedelta(days=1)).isoformat()
    active = _controls(cfg, target, feed)
    agent = cfg['agent_id']
    path = _path()
    previous = {}
    if os.path.lexists(path):
        saved = _read(path, _stamp(path))
        _check(saved['agent_id']==agent, '素材快照代理商不符')
        previous = saved['days']
    def missing_accounts(key, controls):
        existing = previous.get(key,{})
        return {aid:amount for aid,amount in controls.items()
                if existing.get(aid,{}).get('full_cents') != amount}
    # A retry of a bounded backfill must not spend its whole budget on a
    # successful first day again. Explicit --day still forces a fresh read.
    selected = {target:missing_accounts(target, active) if missing_only or backfill_from else active}
    pending, blocked = [], []
    if backfill_from is not None:
        first = date.fromisoformat(agent_feed._validate_day(backfill_from))
        for offset in range(1, BACKFILL_WINDOW_DAYS):
            prior = date.fromisoformat(target) - timedelta(days=offset)
            if prior < first:
                break
            key = prior.isoformat()
            try:
                controls = _controls(cfg, key, feed)
            except (ValueError, KeyError, TypeError):
                # Upstream must first provide a trusted basis. Never guess an
                # account's ownership or allocate from a different day.
                blocked.append(key)
                continue
            missing = missing_accounts(key, controls)
            if not missing:
                continue
            if len(selected) <= MAX_BACKFILL:
                selected[key] = missing
            else:
                pending.append(key)
    limited, count = _meter(cfg['max_requests'], get)
    days = []
    for index, (key, totals) in enumerate(selected.items()):
        # Four plan queries plus two tag queries for at least one positive plan.
        minimum = 6 * len(totals)
        if enabled and index and count() + minimum > cfg['max_requests']:
            pending = list(selected)[index:] + pending
            break
        info = dict(day=key, query_accounts=len(totals), batches=(len(totals)+BATCH-1)//BATCH,
                    minimum_requests=minimum)
        if enabled:
            rows = _collect_batches(key, totals, limited)
            if rows:
                publish(agent, key, rows)
            info['verified'] = len(rows)
        days.append(info)
    return dict(enabled=enabled, accounts=len(cfg['advertiser_ids']), zero_spend=len(cfg['advertiser_ids'])-len(active),
                days=days, pending_days=pending, blocked_days=blocked, requests=count(), max_requests=cfg['max_requests'])


def main(argv=None):
    parser = argparse.ArgumentParser(description='千川全域首发与优质视频消耗采集（不用于返点结算）')
    parser.add_argument('--config',required=True, type=Path)
    parser.add_argument('--day',help='北京时间 YYYY-MM-DD，默认昨天')
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument('--collect',action='store_true',help='显式执行只读联网采集并更新快照')
    mode.add_argument('--plan',action='store_true',help='仅本机检查覆盖与缺口，不联网不写入')
    parser.add_argument('--backfill-from',help='补采起日 YYYY-MM-DD，近七个完整日内最多额外两天')
    parser.add_argument('--missing-only', action='store_true', help='跳过已核过相同全域金额的账户')
    options = parser.parse_args(argv)
    if not options.collect and not options.plan:
        print('未启用素材采集，不发起请求。')
        return 0
    try:
        import agent_read
        cfg = json.loads(options.config.read_bytes(),object_pairs_hook=_unique)
        sink = _path()
        for raw in (options.config, os.getenv('ERP_AGENT_FILE'), os.getenv('ERP_MATERIAL_FILE'),
                    os.getenv('ERP_QC_STANDARD_MATERIAL_FILE'), os.getenv('ERP_QC_TOTAL_MATERIAL_FILE')):
            if raw:
                _check(Path(raw).resolve()!=sink.resolve(), '素材快照不可覆盖其他数据源')
        start = options.backfill_from
        if start is None and not options.day and os.getenv('HEXU_QC_BACKFILL')=='1':
            start = os.getenv('HEXU_QC_BACKFILL_FROM')
            _check(start, '请指定素材补采起日')
        result = run_schedule(cfg, agent_read.load(), day=options.day,
                              backfill_from=start, enabled=options.collect, missing_only=options.missing_only)
    except (OSError, ValueError, LookupError, TypeError, OverflowError, RecursionError, http.client.HTTPException):
        # Raw errors can include provider content, account names or credentials.
        print('素材采集或预检失败，未发布失败日。请核对授权、全域日耗、计划分页及请求上限。')
        return 1
    print(json.dumps(result, ensure_ascii=False))
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
