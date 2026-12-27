"""Open the private Jackyun order snapshot in a private, loopback-only ERP."""
import argparse
import contextlib
import fcntl
from datetime import datetime
from socketserver import ThreadingMixIn
from wsgiref.simple_server import WSGIServer
import sqlite3
import io
import os
from pathlib import Path
import secrets
import signal
import stat
import sys
import tempfile
from unittest.mock import patch
from urllib.parse import parse_qs
import webbrowser

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from qa import jky_acceptance, acceptance_reports, jky_month, local_qc_reports, local_books, local_owner_review

USER = 'localfinance'
FULL_USER = jky_acceptance.USER
ORDER_FILE = 'orders.sqlite3'
SALES = '/api/sales-desk'
LOCAL_EDITS = {
    'line', 'order_note', 'rule', 'rate', 'contract_price', 'cost_rule', 'remove_cost_rule',
    'batch_sheet', 'batch_assign', 'batch_unassign', 'batch_price', 'group_price',
    'invoice_need', 'incoming_draft', 'incoming_draft_clear', 'incoming_invoice',
    'product_label', 'alias_review', 'alias_remove',
}


def private_orders():
    data = ROOT / 'data'
    folder = data / 'jky-private'
    orders = folder / ORDER_FILE
    if data.is_symlink():
        raise ValueError('订单目录不能是符号链接')
    parent = folder.lstat()
    if (not stat.S_ISDIR(parent.st_mode) or stat.S_IMODE(parent.st_mode) != 0o700
            or parent.st_uid != os.geteuid()):
        raise ValueError('订单目录须为本人所有，权限为 0700')
    file = orders.lstat()
    if (not stat.S_ISREG(file.st_mode) or stat.S_IMODE(file.st_mode) != 0o600
            or file.st_nlink != 1 or file.st_uid != os.geteuid()):
        raise ValueError('订单快照须为本人所有的独立文件，权限为 0600')
    return orders


@contextlib.contextmanager
def ledger_folder(source, keep, full=False, separate=False):
    if not keep:
        with tempfile.TemporaryDirectory(prefix='hexu-orders-') as folder:
            yield Path(folder)
        return
    prefix = 'window' if source.name == 'orders-window.sqlite3' else 'local'
    if source.name in ('orders-month.sqlite3','orders-recent.sqlite3','orders-export.sqlite3','orders-partial.sqlite3'):
        prefix = source.stem
    folder = source.parent / (prefix + ('-assistant-acceptance' if separate else '-acceptance' if full else '-review'))
    marker = 'acceptance-v1' if full else 'v1'
    folder.mkdir(mode=0o700,exist_ok=True)
    if (folder.is_symlink() or not folder.is_dir() or folder.stat().st_uid!=os.geteuid()
            or stat.S_IMODE(folder.stat().st_mode)!=0o700):
        raise ValueError('账本目录不可用')
    # Only this launcher's dedicated ledger may have its short-lived login rotated.
    with open(folder/'.session','a',opener=lambda p,f:os.open(p,f|os.O_NOFOLLOW,0o600)) as lock:
        fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
        for item in folder.iterdir():
            info=item.lstat()
            if (full and item.name == 'archive' and stat.S_ISDIR(info.st_mode)
                    and info.st_uid == os.geteuid() and stat.S_IMODE(info.st_mode) == 0o700):
                continue
            if (not stat.S_ISREG(info.st_mode) or info.st_uid!=os.geteuid() or info.st_nlink!=1
                    or info.st_mode & 0o077):
                raise ValueError('私人账本路径不可用')
        path=folder/'local.sqlite3'
        if path.exists():
            with contextlib.closing(sqlite3.connect(path.as_uri()+'?mode=ro',uri=True)) as read:
                if read.execute("SELECT value FROM erp_settings WHERE key='local_jky_ledger'").fetchone()!=(marker,):
                    raise ValueError('非本机校对账本')
        yield folder


@contextlib.contextmanager
def workspace(*, keep=False, full=False, separate=False, local_rules=False):
    source = private_orders()
    with ledger_folder(source, keep, full, separate) as folder:
        # Inherit neither ERP sources nor API keys, provider settings or proxy credentials.
        env = {k: os.environ[k] for k in ('HOME', 'PATH', 'LANG', 'LC_ALL', 'DISPLAY') if k in os.environ}
        env.update(ERP_DB=str(Path(folder) / 'local.sqlite3'), ERP_COMPACT_ONLY='1',
                   ERP_LOCAL_CONTEXT='acceptance' if full else 'reports', ERP_DEMO='0', ERP_SECURE_COOKIE='0',
                   ERP_EMPLOYEE_PROVIDERS='', ERP_JKY_ORDERS_FILE=str(source),
                   ERP_ADMIN_USER=FULL_USER if full else 'bootstrap', ERP_ADMIN_PASSWORD=secrets.token_urlsafe(32))
        if full and local_rules:
            env['ERP_LOCAL_RULES']='1'
        with patch.dict(os.environ, env, clear=True), contextlib.ExitStack() as stack:
            if full:
                from qa import jky_full_stock
                import source_calibration, jky_goods_brand
                stack.enter_context(patch.object(source_calibration, 'ROOT', source.parent))
                stack.enter_context(patch.object(jky_goods_brand, 'ROOT', source.parent))
                if not stack.enter_context(local_qc_reports.proxy_feed(source.parent,strict=False)):
                    stack.enter_context(jky_acceptance.offline(Path(folder)))
                if source.name in ('orders-six.sqlite3','orders-partial.sqlite3'):
                    from qa import sales_period
                    stack.enter_context(sales_period.scope())
                    os.environ['ERP_LOCAL_CALENDAR']='1'
                if source.name in ('orders-month.sqlite3','orders-export.sqlite3'):
                    stack.enter_context(jky_month.month_scope())
                    os.environ['ERP_LOCAL_CALENDAR']='1'
                    if source.name=='orders-export.sqlite3':
                        with contextlib.closing(sqlite3.connect(source.as_uri()+'?mode=ro',uri=True)) as export:
                            if export.execute("SELECT 1 FROM lines WHERE ordered_at='' LIMIT 1").fetchone():
                                os.environ['ERP_LOCAL_EXPORT']='1'
                                cutoff,=export.execute('SELECT end FROM snapshot').fetchone()
                                stack.enter_context(patch.object(jky_month.snap,'LOCAL_EXPORT_END',cutoff))
                import jky_financial
                from qa import local_jky_finance
                finance=source.parent/local_jky_finance.HISTORY
                if finance.exists():
                    local_jky_finance._private(finance)
                    doc=jky_financial._load(finance)
                    os.environ.update(ERP_JKY_FINANCE_FILE=str(finance),ERP_JKY_CUSTOMER_COMPANY_ID=doc['scope']['companyId'])
                stack.enter_context(jky_full_stock.attach(source.parent))
            import server
            import staff_modules
            old_mask=os.umask(0o077)
            try:
                server.initialize()
            finally:
                os.umask(old_mask)
            del os.environ['ERP_ADMIN_PASSWORD']
            password = secrets.token_urlsafe(18)
            with contextlib.closing(server.connect()) as db, db:
                if keep or (full and (local_rules or separate)):
                    db.execute("INSERT OR IGNORE INTO erp_settings(key,value) VALUES('local_jky_ledger',?)",
                               ('acceptance-v1' if full else 'v1',))
                    db.commit()
                if full:
                    from qa import assistant_history
                    assistant_history.initialize(db)
                    from qa import focus
                    focus.init(db)
                    local_books.initialize(db)
                    from qa import auto_review
                    auto_review.init(db)
                    from qa import local_scoped_ads
                    server.maintain_user(db, FULL_USER, password, 'admin')
                    local_scoped_ads.seed_catalog(db)
                else:
                    server.maintain_user(db, USER, password, 'finance')
                    members = server.staff_list(db)
                    staff = {row['name']: row for row in members}
                    staff_modules.save(db, dict(username=USER, version=staff[USER]['version'],
                                                modules=['sales', 'finance']),
                                       dict(id=staff['bootstrap']['user_id']), members)
            if full:
                from qa.prepare_reports import prepare
                prepare(source,FULL_USER)
                if keep:
                    from qa import focus_worker
                    stack.enter_context(focus_worker.background(source))
                    if separate and source.name=='orders-partial.sqlite3':
                        stack.enter_context(auto_review.background(source))
            yield password


def local_app(port, *, full=False):
    import server
    application = server.application
    if full:
        if os.getenv('ERP_LOCAL_CONTEXT') != 'acceptance':
            raise RuntimeError('仅可在独立验收账套开启完整模式')
        from local_archive.gateway import mount
        application = mount(application, server.dbpath().parent / 'archive')
        application = acceptance_reports.mount(application,private_orders())
    host = f'127.0.0.1:{port}'
    # Browser cookies are shared across loopback ports. Keep this login separate.
    cookie = f'hexu_acceptance_{port}' if full else f'hexu_orders_{port}'

    def run(env, respond):
        def deny():
            respond('403 Forbidden', [('Content-Type', 'application/json'), ('Cache-Control', 'no-store')])
            return [server.json_bytes({'error': '本机订单核对未开放此操作'})]

        if (env.get('REMOTE_ADDR') != '127.0.0.1' or env.get('HTTP_HOST') != host
                or any(env.get(k) for k in ('HTTP_FORWARDED', 'HTTP_X_FORWARDED_FOR', 'HTTP_X_FORWARDED_HOST','HTTP_X_REAL_IP'))
                or (env.get('HTTP_SEC_FETCH_SITE') in ('cross-site','same-site') and env.get('PATH_INFO') != '/')
                or env.get('HTTP_ORIGIN', 'http://' + host) != 'http://' + host):
            return deny()
        path = env['PATH_INFO']
        method = env['REQUEST_METHOD']
        from qa import jky_assistant
        if full and (os.getenv('ERP_LOCAL_DEEPSEEK')=='1' or jky_assistant.local_rules()):
            if path in jky_assistant.ROUTES or path=='/api/session':
                env['hexu.real_agent']=(private_orders(),os.getenv('ERP_LOCAL_MODEL_PROXY',''))
        if method == 'POST':
            if path not in ('/api/login', '/api/logout', SALES) and not (env.get('hexu.real_agent') and path in jky_assistant.ROUTES) and not (full and path in jky_acceptance.WRITE | {acceptance_reports.auto_review.PATH,local_books.PATH,local_owner_review.PATH,acceptance_reports.customer_price_book.PATH,acceptance_reports.distribution.PATH}):
                return deny()
            if path in (SALES, '/api/assistant'):
                try:
                    data = server.parse_json(env)
                    body = server.json_bytes(data)
                except (server.ResponseError, ValueError):
                    return deny()
                if path == SALES and (not isinstance(data.get('action'), str) or
                        data['action'] not in LOCAL_EDITS and not (full and (data['action'] in jky_acceptance.SALES_EDITS or
                            data['action'] in ('source_cost_override','source_supplier_mapping')))):
                    return deny()
                if path == '/api/assistant' and not jky_acceptance.local_assistant(data):
                    return deny()
                env['wsgi.input'] = io.BytesIO(body)
                env['CONTENT_LENGTH'] = str(len(body))
        elif method != 'GET' or not (path in ('/', '/static/compact-login.js', '/static/compact-login.css',
                                               '/api/session', SALES, server.UI_PREVIEW)
                                     or path.startswith(server.UI_PREVIEW + 'assets/')
                                     or (full and path in jky_acceptance.READ | acceptance_reports.ROUTES |
                                         {'/static/compact-ads.js','/static/compact-ads.css'})):
            return deny()
        if path == SALES or (full and path in jky_acceptance.READ | jky_acceptance.WRITE | acceptance_reports.ROUTES):
            try:
                if path == SALES and 'wechat' in parse_qs(env.get('QUERY_STRING', ''), max_num_fields=80).get('view', []):
                    return deny()
                if str(private_orders()) != os.environ['ERP_JKY_ORDERS_FILE']:
                    return deny()
            except (ValueError, OSError):
                return deny()

        env['HTTP_COOKIE'] = '; '.join(
            'erp_sid=' + item.strip().split('=', 1)[1] for item in env.get('HTTP_COOKIE', '').split(';')
            if item.strip().startswith(cookie + '='))

        def headers(status, values):
            return respond(status, [(k, v.replace('erp_sid=', cookie + '=', 1) if k == 'Set-Cookie' else v)
                                    for k, v in values])

        # The standard login reloads / after authentication, dropping #orders.
        if path == '/' and env['HTTP_COOKIE']:
            with contextlib.closing(server.connect()) as db:
                who=server.session(db,env)
                if who and not who['ad_scoped']:
                    respond('302 Found', [('Location', server.UI_PREVIEW + ('' if full else '#orders')),
                                          ('Content-Type', 'text/plain'), ('Cache-Control', 'no-store')])
                    return []
        return application(env, headers)
    return run


def check(password, *, full=False, through=None):
    import order_snapshot
    import server
    from qa.p0_wsgi import TestClient
    client = TestClient()
    with patch.object(server, 'application', local_app(10180, full=full)):
        auth = client.call('/api/login', dict(username=FULL_USER if full else USER, password=password))
        if full:
            if (auth.get('local_context') != 'acceptance' or auth.get('role') != 'admin'
                    or auth.get('modules') is not None or not auth.get('agent_feed')
                    or not {SALES,'/api/collection-desk'}.issubset(auth.get('desk_writes', ()))
                    or client.call('/api/session').get('local_archive') != 'private'):
                raise RuntimeError('本机完整账套未隔离')
            for endpoint in ('/api/finance-control', '/api/collection-desk?view=balances',
                             SALES+'?view=invoice_summary', '/api/trade/settlements?side=ar',
                             '/api/trade/groups', '/api/trade/stock?include_jackyun=1',
                             '/api/staff', '/api/integrations', '/api/ad-monitor'):
                client.call(endpoint)
        elif (auth.get('local_context') != 'reports' or auth.get('role') != 'finance'
                or set(auth['modules']) != {'sales', 'finance'} or auth.get('agent_feed')):
            raise RuntimeError('本机账套未隔离')
        if client.request('/')['status'] != 302 or client.request(server.UI_PREVIEW)['status'] != 200:
            raise RuntimeError('订单页面不可用')
        cutoff=through or auth['today']
        path = SALES + '?view=source&offset=0&until=' + cutoff
        orders = client.call(path)['snapshot']
        review = client.call(path + '&pricing=review')['snapshot']
        original = order_snapshot.page(private_orders(), until=cutoff)
        if (original['state'] not in ('ready', 'stale') or not original['rows']
                or any(p['source'] != 'jackyun' or p['state'] != original['state']
                       or p['observed_at'] != original['observed_at'] for p in (orders, review))
                or any(orders[k] != original[k] for k in ('total', 'order_count'))
                or [r['line_id'] for r in original['rows']] != [r['line_id'] for r in orders['rows']]
                or review.get('pricing') != 'review' or not 0 <= review['total'] <= orders['total']
                or len(review['rows']) != min(review['total'], review['limit'])
                or any(not r.get('review_issues') for r in review['rows'])):
            raise RuntimeError('订单和复核范围核对失败')
        client.call('/api/logout', {})
        return orders['order_count'], orders['total'], review['total'], original['state']


class LocalServer(ThreadingMixIn, WSGIServer):
    """Let the local portal keep serving while a model or large report is busy."""
    daemon_threads = True
    request_queue_size = 16


def validation_root(day):
    """Only select an existing dated private snapshot, never create or follow a path."""
    if len(day)!=8 or not day.isascii() or not day.isdigit():
        raise ValueError('需要八位日期')
    datetime.strptime(day,'%Y%m%d')
    path=ROOT/'data'/'jky-private'/('validation-'+day+'-live')
    if path.resolve()!=path or not path.is_dir():
        raise ValueError('本地快照路径无效')
    info=path.stat()
    if info.st_uid!=os.geteuid() or stat.S_IMODE(info.st_mode)!=0o700:
        raise ValueError('本地快照权限无效')
    return path


def serve(password, open_browser, *, full=False, port=0):
    import server

    class LocalRequest(server.RequestHandler):
        timeout = 5

        def log_message(self, *args):
            pass

    with server.make_server('127.0.0.1', port, None, server_class=LocalServer, handler_class=LocalRequest) as httpd:
        app=local_app(httpd.server_port, full=full)
        def threaded(env, respond):
            env['wsgi.multithread']=True
            return app(env,respond)
        httpd.set_app(threaded)
        url = f'http://127.0.0.1:{httpd.server_port}/' + ('#home' if full else '#orders')
        print('禾序 ERP · 本地完整验收' if full else '禾序 ERP · 吉客云实单核对', url,
              '\n原单只读。操作保存在本机独立账本，不会回写吉客云。按 Ctrl+C 关闭服务。'
              '\n本次账号', FULL_USER if full else USER, '\n本次临时密码', password, flush=True)
        if open_browser:
            webbrowser.open(url)
        httpd.serve_forever()


def main(argv=None):
    parser = argparse.ArgumentParser(description='在本机独立账本中核对吉客云订单')
    options = parser.add_mutually_exclusive_group()
    options.add_argument('--open', action='store_true', help='在浏览器中打开订单明细')
    options.add_argument('--check', action='store_true', help='仅在进程内验证 ERP 读数')
    parser.add_argument('--window',action='store_true',help='只使用最近 24 小时修改的订单快照')
    parser.add_argument('--full',action='store_true',help='本地完整管理员验收，账本和资料独立保存，禁止外发')
    parser.add_argument('--sales-history',action='store_true',help='用半年续采快照和独立临时账本验收')
    parser.add_argument('--port',type=int,default=0,help='指定本机监听端口，默认随机分配')
    parser.add_argument('--ui-build',type=Path,help='使用本机独立构建的预览界面')
    parser.add_argument('--deepseek',action='store_true',help='本机管理员和销售启用 DeepSeek Harness，只发送固定只读查询类型')
    parser.add_argument('--snapshot-day',metavar='YYYYMMDD',help='使用指定日期的独立本机验收副本和账本，配合 --full --sales-history')
    args = parser.parse_args(argv)
    if args.snapshot_day is not None and not (args.full and args.sales_history):
        parser.error('指定快照需同时使用 --full --sales-history')
    if args.sales_history and (not args.full or args.window):
        parser.error('半年验收仅支持本地完整模式，不能叠加 24 小时快照')
    if args.deepseek and not args.full:
        parser.error('DeepSeek 仅可用于完整本地验收')
    proxy=os.getenv('HTTPS_PROXY','') if args.deepseek else ''
    if args.port and not 1024<=args.port<=65535:
        parser.error('请使用 1024 至 65535 之间的本机端口')
    if args.ui_build and (not args.full or not args.ui_build.is_dir() or
                          not (args.ui_build/'index.html').is_file()):
        parser.error('独立界面构建仅适用于完整本地验收，且须包含 index.html')
    if not args.check and not sys.stdout.isatty():
        parser.error('请在本机终端启动，避免临时密码写入文件')
    try:
        file='orders-window.sqlite3' if args.window else 'orders.sqlite3'
        if args.full and not args.window:
            choices=('orders-month.sqlite3','orders-export.sqlite3','orders-recent.sqlite3')
            file=next((f for f in choices if (ROOT/'data'/'jky-private'/f).is_file()),file)
        with contextlib.ExitStack() as stack:
            if args.snapshot_day is not None:
                stack.enter_context(patch.object(sys.modules[__name__],'ROOT',validation_root(args.snapshot_day)))
            if args.sales_history:
                file='orders-partial.sqlite3'
            stack.enter_context(patch.object(sys.modules[__name__],'ORDER_FILE',file))
            password = stack.enter_context(workspace(keep=not args.check, full=args.full, separate=args.deepseek))
            if args.deepseek:
                os.environ.update(ERP_LOCAL_DEEPSEEK='1',ERP_LOCAL_MODEL_PROXY=proxy)
                import wechat_intake
                wechat_intake.prepare_ocr(Path(stack.enter_context(tempfile.TemporaryDirectory())))
            if args.ui_build:
                import server
                stack.enter_context(patch.object(server,'UI_PREVIEW_WEB',args.ui_build.resolve()))
            through=None
            if args.sales_history:
                with contextlib.closing(sqlite3.connect(private_orders().as_uri()+'?mode=ro&immutable=1',uri=True)) as source:
                    through=source.execute('SELECT end FROM snapshot').fetchone()[0][:10]
            count, rows, review, state = check(password, full=args.full,through=through)
            summary = '快照已过期，待复核统计暂停，请先更新快照' if state == 'stale' else f'待复核 {review} 行'
            print(f'订单核验通过，共 {count} 单、{rows} 行，{summary}。')
            if not args.check:
                serve(password, args.open, full=args.full, port=args.port)
    except KeyboardInterrupt:
        pass
    except Exception:
        # Never include a QA response, business field or generated password in diagnostics.
        raise SystemExit('无法核验本机订单。请确认未重复启动，检查快照、私有目录与前端构建。') from None


if __name__ == '__main__':
    # Release the local lock on Terminal close just as on Ctrl+C.
    for sig in (signal.SIGHUP, signal.SIGTERM):
        signal.signal(sig, signal.default_int_handler)
    main()
