"""Production suite. Retain the production auth, collector and staff restrictions."""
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

def mirror(src,dest):
    """Copy only configured atomic snapshots, never a directory or credentials."""
    src=Path(src)
    st=src.lstat()
    if not stat.S_ISREG(st.st_mode) or st.st_mode&0o022 or st.st_size>512*1024**2:
        raise ValueError('快照权限或大小异常')
    stamp=(st.st_dev,st.st_ino,st.st_size,st.st_mtime_ns)
    if _versions.get(dest)==stamp and dest.is_file():
        return
    tmp=None
    try:
        with open(src,'rb',opener=lambda p,f:os.open(p,f|os.O_NOFOLLOW)) as inp, tempfile.NamedTemporaryFile(dir=dest.parent,delete=False) as out:
            tmp=Path(out.name)
            import shutil
            shutil.copyfileobj(inp,out)
            if not os.path.samestat(st,os.fstat(inp.fileno())) or out.tell()!=st.st_size:
                raise ValueError('快照更新中')
        os.replace(tmp,dest)
        _versions[dest]=stamp
    finally:
        if tmp:tmp.unlink(missing_ok=True)

def refresh():
    global _checked
    with _lock:
        if time.monotonic()<_checked:return
        root=folder()
        root.mkdir(mode=0o700,exist_ok=True)
        st=root.lstat()
        if not stat.S_ISDIR(st.st_mode) or st.st_uid!=os.geteuid() or st.st_mode&0o077:
            raise ValueError('业务资料目录权限异常')
        mirror(os.environ['ERP_SUITE_SOURCE'],root/'orders.sqlite3')
        for key,name in [('ERP_JKY_FINANCE_FILE','finance-history.json'),('ERP_AGENT_FILE','ads.json')]:
            if os.getenv(key) and Path(os.environ[key]).is_file():
                try:mirror(os.environ[key],root/name)
                except (OSError,ValueError):
                    import logging
                    logging.warning('Failed to refresh %s',name)
        _checked=time.monotonic()+5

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
    os.environ['ERP_SUITE_SOURCE']=os.environ['ERP_JKY_ORDERS_FILE']
    source=folder()/'orders.sqlite3'
    refresh()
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
            try:refresh()
            except (OSError,ValueError):
                import logging
                logging.exception('订单快照更新失败')
                if path not in ('/api/session','/api/login','/api/logout','/api/staff'):
                    start('503 Service Unavailable',[('Content-Type','application/json'),('Cache-Control','no-store')])
                    return [server.json_bytes(dict(error='订单同步异常，请稍后再试'))]
        if path in ('/api/session','/api/agent/chat'):
            env['hexu.real_agent']=(source,None)
        if path.startswith('/api/local-') and env['REQUEST_METHOD'] not in ('GET','POST'):
            start('405 Method Not Allowed',[])
            return []
        return mounted(env,start)
    return run
