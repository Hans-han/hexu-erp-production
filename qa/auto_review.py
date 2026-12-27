"""Local, whole-order review. Workers may route exceptions, never submit invoices."""
from collections import Counter
from contextlib import closing, contextmanager
import hashlib
import hmac
from http import HTTPStatus
import logging
import os
from pathlib import Path
import re
import sqlite3
import threading
from time import monotonic
from urllib.parse import parse_qs

import full_runtime
import order_snapshot
import sales_desk
import server
import staff_modules
from qa import auto_dispatch

PATH = '/api/local/auto-review'
SIZE = 20
INTERVAL = 300
LABELS = dict(identity='双单号完整', amount='双源销售金额一致', customer='客户已关联',
              quote='客户报价一致', supply='供货凭证匹配', after_sales='售后通过', priced='已核价')
FILTERS = ('all', 'ready', 'exception', 'assigned', 'unassigned', 'review', 'submitted', 'exempt')
_LOCK = threading.Lock()
_CACHE = {}
_WORKERS = {}


def init(db):
    auto_dispatch.init(db)
    db.execute("""CREATE TABLE IF NOT EXISTS local_review_runs(
        id INTEGER PRIMARY KEY, revision TEXT NOT NULL, actor INTEGER NOT NULL,
        mode TEXT NOT NULL, orders INTEGER NOT NULL, matched INTEGER NOT NULL,
        ready INTEGER NOT NULL, assigned INTEGER NOT NULL, created TEXT NOT NULL)""")


def _local(db, path):
    if (os.getenv('ERP_LOCAL_CONTEXT') != 'acceptance' or full_runtime.enabled()
            or os.getenv('ERP_FINANCE_REHEARSAL') == '1' or server.demo_mode()
            or str(path) != os.getenv('ERP_JKY_ORDERS_FILE')
            or not db.execute("SELECT 1 FROM erp_settings WHERE key='local_jky_ledger' AND value='acceptance-v1'").fetchone()):
        raise PermissionError


def _access(db, who):
    if (not who or who['ad_scoped'] or server.ai_reader(who) or server.reserved_staff(who['name'])
            or not server.business_desks.allowed(who, '/api/sales-desk')):
        raise PermissionError
    modules = staff_modules.selection(db, who)
    if who['role'] == 'admin' and who['name'] == 'localadmin' and modules is None:
        return True
    if who['role'] == 'sales' and {'sales', 'crosscheck'} <= set(modules or ()):
        return False
    raise PermissionError


def _current(db, env):
    who = server.session(db, env)
    if not who or not hmac.compare_digest(env.get('HTTP_X_CSRF_TOKEN','').encode(), who['csrf'].encode()):
        raise PermissionError
    _access(db, who)
    return dict(who)


def _files(path):
    files = []
    for p in sorted(path.parent.iterdir()):
        if p.suffix == '.json' or p.name.startswith(path.name):
            st = p.lstat()
            files.append((p.name, st.st_dev, st.st_ino, st.st_size, st.st_mtime_ns, st.st_ctime_ns))
    return (str(path), tuple(files))


def _revision(db, path):
    # Logins, task acknowledgments and assistant history do not change a price.
    # The sales desk journals mutations in sd_changes. Independent evidence
    # tables (including revoked agreements) also participate in this token.
    stamp = hashlib.sha256(repr(_files(path)).encode())
    st = server.dbpath().stat()
    stamp.update(str((st.st_dev, st.st_ino, db.execute('SELECT MAX(id) FROM sd_changes').fetchone()[0])).encode())
    tables = {row[0] for row in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    for table in ('local_distribution','local_customer_prices','fin_control','sd_titles',
                  'sd_adjustments','sd_source_calibration','sd_invoice_needs','sd_reviewed_assignments'):
        if table in tables:
            stamp.update(table.encode())
            for row in db.execute('SELECT * FROM '+table+' ORDER BY rowid'):
                stamp.update(repr(tuple(row)).encode())
    return stamp.hexdigest()


def _scan(path, force=False):
    """Perform the long scan outside the writer transaction, never cache a projection."""
    from qa import auto_match
    with _LOCK, closing(server.connect()) as db:
        _local(db, path)
        db.execute('PRAGMA query_only=ON')
        db.execute('BEGIN')
        revision = _revision(db, path)
        if not force and revision == _CACHE.get('revision') and monotonic() < _CACHE['expires']:
            return revision, _CACHE['doc']
        doc = auto_match.build(path, db)
        if revision != _revision(db, path):
            raise server.ResponseError(409, '校对期间资料发生变化，请重新校对')
        if len({r['order_no'] for r in doc['rows']}) != len(doc['rows']):
            raise ValueError('duplicate order number')
        _CACHE.update(revision=revision, doc=doc, expires=monotonic()+60)
        return revision, doc


def _check(db, path, revision):
    if _revision(db, path) != revision:
        raise server.ResponseError(409, '订单或核价资料已经变化，请刷新后重试')


def _record(db, doc, revision, actor, mode):
    if doc['stale']:
        raise server.ResponseError(409, '原单快照已过期，请先更新吉客云数据')
    rows = doc['rows']
    routes = auto_dispatch.reconcile(db, rows, actor)
    assigned = sum(r['user_id'] is not None for r in routes.values())
    db.execute("""INSERT INTO local_review_runs(revision,actor,mode,orders,matched,ready,assigned,created)
                VALUES(?,?,?,?,?,?,?,?)""", (revision, actor, mode, len(rows),
                sum(r['matched'] for r in rows), sum(r['sendable'] for r in rows),
                assigned, str(order_snapshot._now())))
    return dict(ok=True, assigned=assigned, unassigned=len(routes)-assigned, message=f'已复检 {len(rows):,} 单，{assigned:,} 单已分配，{len(routes)-assigned:,} 单待主管确认')


def _submit(db, who, body, doc, revision):
    if (set(body) != {'action','orders','revision','confirm'} or body['confirm'] is not True
            or not isinstance(body['orders'],list) or not 1 <= len(body['orders']) <= 20
            or any(not isinstance(n,str) or not n for n in body['orders'])
            or len(set(body['orders'])) != len(body['orders'])):
        raise server.ResponseError(400, '请核对勾选的整单并确认，单批最多 20 单')
    if doc['stale'] or body['revision'] != revision:
        raise server.ResponseError(409, '原单或核价结果已发生变化，请重新校对')
    ready = {r['order_no']:r for r in doc['rows'] if r['sendable'] and r['state']=='ready'}
    entries = []
    for no in body['orders']:
        row = ready.get(no)
        if (not row or not row.get('whole') or not row.get('matched') or not row['checks']['priced'] or not row['entries'] or
                not {e['line_id'] for e in row['entries']} <= {r['line_id'] for r in row['lines']}):
            raise server.ResponseError(409, '所选订单未全部通过送审检查，未提交任何申请')
        entries.extend(row['entries'])
    if len(entries) > 50:
        raise server.ResponseError(400, '单批超过 50 行申请，请按整单分批选择')
    # No client-supplied price, line ID, title, tax field or invoice type.
    version = db.execute('SELECT coalesce(max(id),0) FROM sd_changes').fetchone()[0]
    try:
        sales_desk.handle(db, who, 'POST', dict(action='invoice_request', version=version, entries=entries))
    except ValueError as exc:
        raise server.ResponseError(409, str(exc)) from None
    return dict(ok=True,message=f'已送本地财务待审核 {len(body["orders"])} 单、{len(entries)} 行，尚未开票')


def _write(db, who, body, doc, revision):
    admin = _access(db, who)
    if body.get('action') == 'progress':
        if set(body) != {'action','order_no','version','progress'}:
            raise server.ResponseError(400, '跟进参数不完整')
        try:
            auto_dispatch.update(db, doc['rows'], who, body['order_no'], body['version'], body['progress'])
        except ValueError as exc:
            raise server.ResponseError(409,str(exc)) from None
        return dict(ok=True, message='已标记待复核，原异常保留' if body['progress']=='review' else
                    '已退回原销售跟进' if admin else '已开始跟进')
    if not admin:
        raise PermissionError
    if body == {'action':'run'}:
        return _record(db, doc, revision, who['id'], 'manual')
    if body.get('action') == 'submit':
        if not server.business_desks.allowed(who, '/api/sales-desk', True):
            raise PermissionError
        return _submit(db,who,body,doc,revision)
    raise server.ResponseError(400, '请选择可用操作')


def _parse(raw):
    if not raw:
        return {}
    try:
        query = parse_qs(raw, keep_blank_values=True, max_num_fields=6, strict_parsing=True)
        if any(len(v)!=1 for v in query.values()) or set(query)-{'filter','q','reason','offset','cluster','exact'}:
            raise ValueError
        values = {k:v[0] for k,v in query.items()}
        if (('exact' in values and (values['exact'] != '1' or not values.get('q','').strip()))
                or values.get('filter','all') not in FILTERS or not re.fullmatch('[0-9]{1,7}',values.get('offset','0'))
                or any(len(v)>80 or not v.isprintable() for v in values.values())):
            raise ValueError
        return values
    except ValueError:
        raise server.ResponseError(400,'请核对校对范围、单号或页码') from None


def _tally(counts):
    return [dict(label=k, count=n) for k,n in counts.most_common()]


def _project(db, path, who, doc, revision, args, *, chosen=None):
    admin = _access(db,who)
    routes = auto_dispatch.snapshot(db,doc['rows'])
    stats = dict.fromkeys(('orders','lines','matched','sendable','assigned','unassigned',
                          'exception','submitted','exempt','review'),0)
    reasons, issues, checks = Counter(), Counter(), Counter()
    key, q = args.get('filter','all'), args.get('q','').strip().casefold()
    reason, offset = args.get('reason',''), int(args.get('offset',0))
    cluster = args.get('cluster','')
    if cluster and not admin:
        raise PermissionError
    groups = None
    if admin and key=='unassigned':
        from qa import auto_clusters
        groups = auto_clusters.groups(path,doc['rows'],routes)
    if cluster and (not groups or cluster not in {g['id'] for g in groups[0]['top']}):
        raise server.ResponseError(409, '渠道分组已变化，请重新选择')
    filtered = []
    for order in doc['rows']:
        state = order['state']
        route = routes.get(order['order_no'], {})
        assigned = route.get('user_id') is not None
        if not admin and (not assigned or route['user_id'] != who['id']):
            continue
        if chosen is not None and (not order['whole'] or any(
                row['line_id'] not in chosen for row in order['lines'])):
            continue
        tags = {'all', state}
        stats['orders'] += 1
        stats['lines'] += len(order['lines'])
        if admin:
            checks.update(k for k,v in order['checks'].items() if v)
            stats['matched'] += int(order['matched'])
            stats['sendable'] += int(order['sendable'])
        # A salesperson sees only a short action list, never cost or upstream evidence.
        blockers = order['reasons'] if admin else _sales_reasons(order)
        if state == 'exception':
            tags.add('assigned' if assigned else 'unassigned')
            if not assigned:
                issues[route['reason']] += 1
            if route.get('progress')=='review':
                tags.add('review')
            reasons.update(dict.fromkeys(blockers,1))
        for tag in tags:
            if tag in stats:
                stats[tag] += 1
        if cluster and groups[1].get(order['order_no'])!=cluster:
            continue
        if key not in tags or (reason and reason not in blockers):
            continue
        if args.get('exact') and order['order_no'] != args['q']:
            continue
        if q and not (any(q in str(order[k] or '').casefold() for k in ('order_no','web_order_no'))
                      or any(q in str(line.get(k) or '').casefold() for line in order['lines'] for k in ('goods_name','sku'))):
            continue
        lead = order['lines'][0]
        filtered.append(dict(order_no=order['order_no'],web_order_no=order['web_order_no'],ordered_at=order['ordered_at'],
            lines=len(order['lines']),billable_lines=len(order['entries']) if admin else 0,goods_name=lead['goods_name'],sku=lead['sku'],state=state,
            matched=admin and order['matched'],sendable=admin and order['sendable'],reasons=blockers,
            owner=route.get('owner',''),account=route.get('account',''),reason=route.get('reason',''),
            **({'owner_hint':order['owner_hint']} if admin and order.get('owner_hint') and not assigned else {}),
            **({'receipts':order['receipts']} if admin and chosen is None and order.get('receipts') else {}),
            progress=route.get('progress','pending'),version=route.get('version','') if assigned else ''))
    filtered.sort(key=lambda r:(r['ordered_at'],r['order_no']),reverse=True)
    last = db.execute('SELECT created FROM local_review_runs ORDER BY id DESC LIMIT 1').fetchone()
    worker = _WORKERS.get(str(path), {})
    limit = SIZE if chosen is None else len(chosen)
    out = dict(admin=admin, start=doc['start'], end=doc['end'], coverage_end=doc['coverage_end'], stale=doc['stale'],
               updated_at=last[0] if last else '', revision=revision if admin else '', stats=stats,
               worker_active=bool(worker), worker_error=worker.get('error','') if admin else '',
               metrics=[], reasons=_tally(reasons), rows=filtered[offset:offset+limit], total=len(filtered),
               offset=offset, size=limit)
    if admin and chosen is None:
        out.update(range_orders=doc['range_orders'],range_lines=doc['range_lines'],line_counts=doc['line_counts'],
            assignment_reasons=_tally(issues),
            metrics=[dict(label=label,count=checks[k],total=stats['orders'],unit='单') for k,label in LABELS.items()])
        for field in ('supplement', 'customer_evidence'):
            if doc.get(field):
                out[field] = doc[field]
        if groups:
            from qa import auto_owners
            out['owner_summary'] = auto_owners.summary(db,doc['rows'],routes)
            out['clusters'] = groups[0]
        if doc.get('receipt_available'):
            out['metrics'].insert(4,dict(label='待核入库候选',count=checks['receipt'],total=stats['orders'],unit='单'))
            out['corroborated_orders'] = doc.get('corroborated_orders')
    return out


def _sales_reasons(row):
    checks = row['checks']
    allowed = [(k, label) for k,label in (('identity','核对订单编号'),('customer','确认客户归属'),
               ('quote','核对客户报价'),('amount','确认销售金额'),('after_sales','补充售后凭证')) if not checks[k]]
    return [item[1] for item in allowed] or ['联系主管复核订单']


def report(path, who, args=None, *, chosen=None):
    path = Path(path)
    with closing(server.connect()) as db:
        _local(db,path)
        _access(db,who)
    revision, doc = _scan(path)
    with closing(server.connect()) as db:
        db.execute('BEGIN')
        _local(db,path)
        _check(db,path,revision)
        return _project(db,path,who,doc,revision,args or {},chosen=chosen)


def handle(env, path):
    try:
        path = Path(path)
        method = env['REQUEST_METHOD']
        if method not in ('GET','POST') or env.get('REMOTE_ADDR')!='127.0.0.1':
            raise PermissionError
        server.verify_origin(env)
        with closing(server.connect()) as db:
            _local(db,path)
            who = _current(db,env)
        if method == 'GET':
            result = report(path,who,_parse(env.get('QUERY_STRING','')))
            with closing(server.connect()) as db:
                if _current(db,env) != who:
                    raise PermissionError
            return '200 OK', result
        body = server.parse_json(env,max_size=8192)
        if not isinstance(body,dict) or env.get('QUERY_STRING'):
            raise server.ResponseError(400,'操作请求无效')
        if who['role']!='admin' and body.get('action')!='progress':
            raise PermissionError
        revision, doc = _scan(path,force=body.get('action') in ('submit','run'))
        with closing(server.connect()) as db, db:
            db.execute('BEGIN IMMEDIATE')
            _local(db,path)
            if _current(db,env) != who:
                raise PermissionError
            _check(db,path,revision)
            before = _files(path)
            result = _write(db,who,body,doc,revision)
            if before != _files(path):
                raise server.ResponseError(409, '原单已更新，本次未保存')
            return '200 OK', result
    except PermissionError:
        return '403 Forbidden',dict(error='请核对登录状态和订单校对权限')
    except server.ResponseError as exc:
        return f'{exc.status} {HTTPStatus(exc.status).phrase}',dict(error=str(exc))
    except (OSError,ValueError,TypeError,KeyError,IndexError,sqlite3.Error,ArithmeticError,AttributeError) as exc:
        logging.warning('自动校对读取失败 (%s)', type(exc).__name__)
        return '503 Service Unavailable',dict(error='本机原单或证据无法核验，请检查快照后重试')


def run_due(path):
    """One scheduled pass, scoped to the acceptance workspace's fixed admin."""
    revision, doc = _scan(path, force=True)
    with closing(server.connect()) as db, db:
        db.execute('BEGIN IMMEDIATE')
        _local(db,path)
        _check(db,path,revision)
        admin = db.execute("SELECT id,name,role,0 AS ad_scoped FROM erp_users WHERE name='localadmin' AND role='admin'").fetchone()
        if not _access(db,admin):
            raise PermissionError
        result = _record(db,doc,revision,admin['id'],'background')
        _check(db,path,revision)
        return result


@contextmanager
def background(path):
    stop = threading.Event()
    status = _WORKERS[str(path)] = {'error':''}
    def loop():
        while not stop.is_set():
            try:
                run_due(path)
                status['error']=''
            except Exception as exc:
                status['error']='本轮未分配，请检查快照时效或重新校对'
                logging.warning('自动分配已暂停 (%s)',type(exc).__name__)
            stop.wait(INTERVAL)
    thread = threading.Thread(name='erp-auto-review',target=loop,daemon=True)
    thread.start()
    try:
        yield
    finally:
        stop.set()
        thread.join()
        _WORKERS.pop(str(path),None)

