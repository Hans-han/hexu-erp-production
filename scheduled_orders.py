"""Local-only scheduled download artifacts. No mailbox, calls, or financial posting."""
import argparse
import base64
from contextlib import closing, nullcontext
from datetime import date, datetime, timedelta
import fcntl
import json
import os
from pathlib import Path
import re
import sqlite3
import stat
import tempfile
from zoneinfo import ZoneInfo

import order_snapshot
import sales_desk
import sales_scope
import sales_workspace
import server
import staff_modules

BJ = ZoneInfo('Asia/Shanghai')
ID = re.compile(r'[a-z0-9][a-z0-9_-]{0,47}')
TIME = re.compile(r'(?:[01]\d|2[0-3]):[0-5]\d')
FIELDS = {'id', 'enabled', 'frequency', 'at', 'starts_on', 'actor', 'kind'}
OPTIONAL = {'client'}


def _date(value):
    found = date.fromisoformat(value)
    if found.isoformat() != value:
        raise ValueError('日期必须按 YYYY-MM-DD')
    return found


def _text(value):
    return isinstance(value, str) and bool(value) and len(value) <= 120 and value.isprintable() and value == value.strip()


def plans(doc):
    if not isinstance(doc, list) or len(doc) > 100:
        raise ValueError('定期导出配置应为列表，最多 100 项')
    seen = set()
    for p in doc:
        if (not isinstance(p, dict) or not FIELDS <= p.keys() or p.keys() - FIELDS - OPTIONAL
                or not isinstance(p['id'], str) or not ID.fullmatch(p['id']) or p['id'] in seen
                or type(p['enabled']) is not bool or p['frequency'] not in ('daily', 'weekly', 'monthly')
                or not isinstance(p['at'], str) or not TIME.fullmatch(p['at'])
                or p['kind'] not in ('orders', 'statement') or not _text(p['actor'])
                or not isinstance(p['starts_on'], str)
                or ('client' in p and (p['kind'] != 'orders' or not _text(p['client'])))):
            raise ValueError('定期导出任务配置无效')
        start = _date(p['starts_on'])
        if p['frequency'] == 'monthly' and start.day > 28:
            raise ValueError('每月任务的生效日须在 1–28 日')
        seen.add(p['id'])
    return doc


def due(plan, when):
    """Completed Beijing calendar day, Mon-Sun week, or calendar month only."""
    if when.tzinfo is None or when.utcoffset() is None:
        raise ValueError('计划执行时间必须有时区')
    local = when.astimezone(BJ)
    today, birth = local.date(), _date(plan['starts_on'])
    if not plan['enabled'] or today < birth or local.strftime('%H:%M') < plan['at']:
        return None
    if plan['frequency'] == 'daily':
        end = today - timedelta(days=1)
        start = end
    elif plan['frequency'] == 'weekly':
        if today.weekday() != birth.weekday():
            return None
        end = today - timedelta(days=today.weekday()+1)
        start = end - timedelta(days=6)
    else:
        if today.day != birth.day:
            return None
        end = today.replace(day=1) - timedelta(days=1)
        start = end.replace(day=1)
    return start.isoformat(), end.isoformat()


def _regular_private(path):
    st = path.lstat()
    if (not stat.S_ISREG(st.st_mode) or st.st_uid != os.geteuid()
            or st.st_mode & 0o077):
        raise ValueError('计划配置、数据源或导出文件须为当前用户所有的私有普通文件')
    return st


def _revision(path):
    st = _regular_private(path)
    return st.st_dev, st.st_ino, st.st_size, st.st_mtime_ns, st.st_ctime_ns


def _directory(path):
    st = path.lstat()
    if not stat.S_ISDIR(st.st_mode) or st.st_uid != os.geteuid() or st.st_mode & 0o077:
        raise ValueError('导出目录须由当前用户所有且不能对其他用户开放')
    return path


def _actor(db, plan):
    member = next((m for m in server.staff_list(db) if m['name'] == plan['actor']), None)
    # Keep the stored role, never inherit a readiness/exploration-mode admin elevation.
    if (member is None or not member['enabled'] or member['reserved'] or member['ad_scoped']
            or member['role'] not in ('admin', 'finance', 'sales')):
        raise PermissionError('当前账号不可定期导出')
    who = dict(id=member['user_id'], name=member['name'], role=member['role'], ad_scoped=False)
    selected = staff_modules.selection(db, who)
    need = {'sales', 'finance'} if plan['kind'] == 'statement' else {'sales'}
    if who['role']=='sales':
        need.add('orders_excel')
    if selected is not None and not need <= set(selected):
        raise PermissionError('当前岗位未取得导出所需模块')
    rights = sales_desk._rights(who)
    if not rights['edit'] or plan['kind'] == 'statement' and not rights['finance']:
        raise PermissionError('当前账号无此导出权限')
    return who


def _coverage(path, start, end):
    with closing(sqlite3.connect(path.as_uri()+'?mode=ro&immutable=1', uri=True)) as db:
        rows = db.execute('SELECT start,end,observed_at FROM snapshot LIMIT 2').fetchall()
        if len(rows) != 1:
            raise ValueError('订单快照元数据缺失')
        lo, hi, observed = rows[0]
        if not lo <= start+' 00:00:00' <= end+' 23:59:59' <= hi:
            return False, False
        if db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='coverage'").fetchone():
            from qa.local_wms import _history_coverage
            db.row_factory = sqlite3.Row
            meta = dict(start=lo, end=hi, observed_at=observed)
            known = set(_history_coverage(db, meta, include_days=True)['collected_dates'])
            first, last = _date(start), _date(end)
            return all((first+timedelta(days=i)).isoformat() in known for i in range((last-first).days+1)), True
        return True, False


def _workbook(db, who, plan, source, start, end):
    if plan['kind'] == 'statement':
        report = sales_desk.handle(db, who, 'GET', dict(view='period_excel', start=start, end=end))
        if report['count'] == 0:
            return None, 'held' if report['held'] else 'no_verified_rows', 0, report['held']
        return base64.b64decode(report['content'], validate=True), 'ready', report['count'], report['held']
    scope = sales_scope.for_user(db, who, orders=True)
    rows = order_snapshot.page(source, until=end, since=start, client=plan.get('client',''),
                               scope=scope, ledger=db, limit=20000)
    if rows['state'] not in ('ready','stale'):
        return None, 'snapshot_not_ready', 0, 0
    if not rows['rows']:
        return None, 'no_visible_rows', 0, 0
    if rows['total'] != len(rows['rows']):
        return None, 'range_too_large', 0, 0
    return sales_workspace.order_rows_workbook(db, rows['rows']), 'ready', rows['total'], 0


def _save(path, workbook):
    with tempfile.NamedTemporaryFile(dir=path.parent, prefix='.workbook-', delete=False) as f:
        scratch = Path(f.name)
        try:
            os.fchmod(f.fileno(), 0o600)
            f.write(workbook)
            f.flush()
            os.fsync(f.fileno())
            os.link(scratch, path)  # Atomic, never overwrite an existing export.
        finally:
            scratch.unlink(missing_ok=True)


def tick(doc, folder, when):
    if (os.getenv('ERP_LOCAL_CONTEXT') != 'acceptance' or os.getenv('ERP_DEMO','0') != '0'
            or os.getenv('ERP_UNIFIED_ADMIN') == '1'):
        raise PermissionError('只允许在分岗本机验收账套执行')
    planned = [(p, due(p, when)) for p in plans(doc)]
    if not any(period for _, period in planned):
        return []
    folder = _directory(Path(folder).absolute())
    source = Path(os.environ['ERP_JKY_ORDERS_FILE']).absolute()
    _regular_private(Path(os.environ['ERP_DB']).absolute())
    results = []
    for plan, period in planned:
        if not period:
            continue
        start,end = period
        task = folder / plan['id']
        task.mkdir(mode=0o700, exist_ok=True)
        _directory(task)
        path = task / (start+'_'+end+'_'+plan['kind']+'.xlsx')
        result = dict(job=plan['id'], start=start, end=end)
        fd = os.open(task/'.tick.lock', os.O_CREAT|os.O_RDONLY|os.O_NOFOLLOW, 0o600)
        with os.fdopen(fd, 'rb') as lock:
            _regular_private(task/'.tick.lock')
            fcntl.flock(lock, fcntl.LOCK_EX)
            try:
                with closing(server.connect()) as db:
                    db.execute('PRAGMA query_only=ON')
                    db.execute('BEGIN')
                    who = _actor(db, plan)  # Recheck role, module and staff status on each invocation.
                    if path.exists() or path.is_symlink():
                        _regular_private(path)
                        result.update(state='already_generated')
                    else:
                        before = _revision(source)
                        covered, archive = _coverage(source, start, end)
                        if not covered:
                            result.update(state='coverage_missing')
                        else:
                            if archive:
                                from qa.sales_period import scope as archive_scope
                            else:
                                archive_scope = nullcontext
                            with archive_scope():
                                report, state, count, held = _workbook(db, who, plan, source, start, end)
                            if _revision(source) != before:
                                result.update(state='snapshot_changed')
                            elif report is not None:
                                _save(path, report)
                                result.update(state='generated', file=path.name, rows=count, held=held)
                            else:
                                result.update(state=state, rows=count, held=held)
            except PermissionError:
                result.update(state='permission_denied')
            except (OSError, ValueError, sqlite3.Error):
                result.update(state='source_unavailable')
        results.append(result)
    return results


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--config', required=True, type=Path)
    parser.add_argument('--output', required=True, type=Path)
    args = parser.parse_args(argv)
    _regular_private(args.config)
    if args.config.stat().st_size > 128*1024:
        raise ValueError('计划配置超过 128 KiB')
    print(json.dumps(tick(json.loads(args.config.read_text()), args.output, datetime.now(BJ)),
                     ensure_ascii=False))


if __name__ == '__main__':
    main()
