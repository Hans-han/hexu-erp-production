"""Production suite. Retain the production auth, collector and staff restrictions."""
import fcntl
import json
import logging
import os
from pathlib import Path
import stat
import tempfile
import threading
import time

def enabled():
    return (os.getenv('ERP_FULL_SUITE')=='1' and os.getenv('ERP_DEMO','0')=='0'
            and not os.getenv('ERP_LOCAL_CONTEXT') and os.getenv('ERP_UNIFIED_ADMIN')!='1'
            and os.getenv('ERP_COMPACT_ONLY')=='1')

def automation():
    return enabled() and os.environ.get('ERP_REPORT_AUTOMATION')=='1'

def available():
    return enabled() or os.getenv('ERP_LOCAL_CONTEXT')=='acceptance'

def folder():
    return Path(os.environ['ERP_DB']).resolve().parent/'suite'

_lock=threading.Lock()
_checked=0
_versions={}
_inputs = {
    'finance-history.json': 'ERP_JKY_FINANCE_FILE',
    'finance-links.json': 'ERP_JKY_FINANCE_LINKS_FILE',
    'stock.json': 'ERP_JKY_INVENTORY_FILE',
    'ads.json': 'ERP_AGENT_FILE',
}
_sources = {**_inputs, 'settlements-month.json':'ERP_JKY_SETTLEMENT_FILE'}
_last_config = None
_last_failed = ()


def configured(name):
    return bool(os.getenv(_sources[name], '').strip())


def readable(name):
    """A retained mirror alone never enables a production source."""
    if not enabled():
        return True
    if name in ('finance-links.json', 'settlements-month.json') and not readable('finance-history.json'):
        return False
    return configured(name) and name not in _last_failed


def revision(names):
    return [(name, os.getenv(_sources[name]), readable(name)) for name in names]


def _stamp(st):
    return (st.st_dev,st.st_ino,st.st_size,st.st_mtime_ns,st.st_ctime_ns)

def _copy_stamp(path):
    try:
        st=path.lstat()
        if stat.S_ISREG(st.st_mode) and st.st_uid==os.geteuid() and not st.st_mode&0o077:
            return _stamp(st)
    except FileNotFoundError:
        pass
    return None


def mirror(src,dest):
    """Copy only configured atomic snapshots, never a directory or credentials."""
    src=Path(src)
    st=src.lstat()
    if not stat.S_ISREG(st.st_mode) or st.st_mode&0o022 or st.st_size>512*1024**2:
        raise ValueError('快照权限或大小异常')
    stamp=_stamp(st)
    copy=_copy_stamp(dest)
    if src.absolute()==dest.absolute():
        if not copy: raise ValueError('业务资料权限异常')
        return
    marker=dest.with_name('.'+dest.name+'.revision')
    # A fresh systemd worker must not replace unchanged files and invalidate
    # every web worker's indexes. Bind both identities, including ctime.
    if copy:
        if _versions.get(dest)==(stamp,copy):
            return
        if _copy_stamp(marker) and marker.stat().st_size<1024:
            if marker.read_bytes()==json.dumps((stamp,copy)).encode():
                _versions[dest]=(stamp,copy)
                return
    tmp=None
    try:
        with open(src,'rb',opener=lambda p,f:os.open(p,f|os.O_NOFOLLOW)) as inp, tempfile.NamedTemporaryFile(dir=dest.parent,delete=False) as out:
            tmp=Path(out.name)
            import shutil
            shutil.copyfileobj(inp,out)
            if stamp!=_stamp(os.fstat(inp.fileno())) or stamp!=_stamp(src.lstat()) or out.tell()!=st.st_size:
                raise ValueError('快照更新中')
            out.flush()
            os.fsync(out.fileno())
        os.replace(tmp,dest)
        pair=(stamp,_copy_stamp(dest))
        with tempfile.NamedTemporaryFile(dir=dest.parent,delete=False) as out:
            tmp=Path(out.name)
            out.write(json.dumps(pair).encode())
        os.replace(tmp,marker)
        _versions[dest]=pair
    finally:
        if tmp:tmp.unlink(missing_ok=True)

def private_folder():
    root=folder()
    root.mkdir(mode=0o700,exist_ok=True)
    st=root.lstat()
    if not stat.S_ISDIR(st.st_mode) or st.st_uid!=os.geteuid() or st.st_mode&0o077:
        raise ValueError('业务资料目录权限异常')
    return root

def refresh(*, scheduled=False, tolerate_orders=False):
    global _checked, _last_config, _last_failed
    failed=[]
    with _lock:
        orders = os.getenv('ERP_SUITE_SOURCE','').strip()
        config = (folder(), orders, tuple(os.getenv(k) for k in _sources.values()))
        if not scheduled and config == _last_config and time.monotonic() < _checked:
            if not tolerate_orders and 'orders.sqlite3' in _last_failed:
                raise ValueError('订单同步异常')
            return list(_last_failed)
        root=private_folder()
        with os.fdopen(os.open(root/'.refresh.lock',os.O_RDWR|os.O_CREAT|os.O_NOFOLLOW,0o600),'r+') as guard:
            fcntl.flock(guard,fcntl.LOCK_EX)
            try:
                if not orders:
                    raise ValueError('订单来源未配置')
                mirror(orders,root/'orders.sqlite3')
            except (OSError,ValueError):
                failed.append('orders.sqlite3')
                logging.warning('Failed to refresh orders.sqlite3')
            for name,key in _inputs.items():
                if not configured(name):continue
                try:
                    mirror(os.environ[key],root/name)
                except (OSError,ValueError):
                    failed.append(name)
                    if scheduled:logging.warning('Failed to refresh %s',name)
        # Conversion validates the settlement and finance companies together.
        # It runs outside the request path and does not hold the mirror lock.
        if scheduled and configured('settlements-month.json'):
            from jky_suite_sync import mirror_settlement
            try:
                if not configured('finance-history.json') or 'finance-history.json' in failed:
                    raise ValueError('财务账套无法核验')
                mirror_settlement(os.environ['ERP_JKY_SETTLEMENT_FILE'],root/'settlements-month.json',
                                  root/'finance-history.json')
            except (OSError,ValueError):
                failed.append('settlements-month.json')
                logging.warning('Settlement projection unavailable')
        _last_config, _last_failed = config, tuple(failed)
        _checked=time.monotonic()+5
        if not scheduled and not tolerate_orders and 'orders.sqlite3' in failed:
            raise ValueError('订单同步异常')
    return failed

def history():
    if enabled():
        path=folder()/'orders-partial.sqlite3'
        if path.is_file():
            from qa.local_wms import _private_file
            return _private_file(path)[0]
    return None

def install(app):
    if not enabled():return app
    from qa import acceptance_reports,local_books
    import server
    from contextlib import closing
    os.environ['ERP_SUITE_SOURCE']=os.getenv('ERP_JKY_ORDERS_FILE','')
    source=folder()/'orders.sqlite3'
    refresh(tolerate_orders=True)
    os.environ['ERP_JKY_ORDERS_FILE']=str(source)
    with closing(server.connect()) as db,db:local_books.initialize(db)
    if automation():
        from qa import assistant_history, focus, focus_worker
        with closing(server.connect()) as db,db:
            assistant_history.initialize(db)
            focus.init(db)
        threading.Thread(name='erp-reports',target=focus_worker.loop,
                         args=(source,threading.Event()),daemon=True).start()
    mounted=acceptance_reports.mount(app,source)
    def run(env,start):
        path=env['PATH_INFO']
        if path.startswith('/api/') and not path.startswith('/api/ui-preview/assets/'):
            # Keep authentication and standalone ad readers available even on
            # cold start. Never pass a failed snapshot into an order mutation.
            auth = path in ('/api/session','/api/login','/api/logout','/api/staff')
            independent = auth or (
                env.get('REQUEST_METHOD')=='GET' and path in (
                    '/api/local-brand-spend','/api/ui-preview/data/ads','/api/ad-monitor',
                    '/api/local-video-material-evidence','/api/local-book',
                    '/api/agency-statements','/api/rebate-source','/api/credit',
                    '/api/trade/stock','/api/trade/groups','/api/trade/payments',
                    '/api/trade/refunds','/api/trade/moves','/api/products/list',
                    '/api/products/detail','/api/products/catalog'))
            try:
                refresh(tolerate_orders=independent)
            except (OSError,ValueError):
                if not auth:
                    start('503 Service Unavailable',[('Content-Type','application/json'),('Cache-Control','no-store')])
                    return [server.json_bytes(dict(error='订单同步异常，请稍后再试'))]
        if path in ('/api/session','/api/agent/chat'):
            env['hexu.real_agent']=(source,None)
        if path.startswith('/api/local-') and env['REQUEST_METHOD'] not in ('GET','POST'):
            start('405 Method Not Allowed',[])
            return []
        return mounted(env,start)
    return run
