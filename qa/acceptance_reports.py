import full_runtime
"""Authorize optional local admin reports and enrich the source response only after server validation."""
import json
import os
import sqlite3
import threading
from contextlib import closing
from urllib.parse import parse_qs
from qa import auto_review,distribution,local_structure,customer_price_book,local_books,local_match,local_wms,local_qc_reports,local_stats,local_operations,local_platform_after as platform_after,local_video_materials,local_owner_review

def _finance_evidence(root,source,args):
    # Load the evidence scanner only after checking the restricted local session.
    from qa import real_finance_evidence
    return real_finance_evidence.report(root,source,args)


def _receipt_review(root,source,args):
    from qa import real_finance_evidence
    return real_finance_evidence.worklist(root,source,args)


def _transit_quotes(root,source,args):
    from qa import transit_quotes
    return transit_quotes.report(root,source,args)


def _transit_exceptions(root,source,args):
    from qa import transit_quotes
    return transit_quotes.exceptions(root,source,args)


def _exception_queue(root,source,args):
    from qa import exception_queue
    return exception_queue.report(root,source,args)


LOCAL_ADMIN_REPORTS={'/api/local-exceptions':_exception_queue,
                     '/api/local-transit-exceptions':_transit_exceptions,
                     '/api/local-transit-quotes':_transit_quotes,
                     '/api/local-structure':local_structure.report,
                     '/api/local-receipt-review':_receipt_review,
                     '/api/local-finance-evidence':_finance_evidence}
EXTENSIONS={**LOCAL_ADMIN_REPORTS,'/api/local-operations':local_operations.report,'/api/local-stats':local_stats.report}
ROUTES=set(EXTENSIONS)|{auto_review.PATH,distribution.PATH,local_books.PATH,local_owner_review.PATH,customer_price_book.PATH,'/api/local-wms','/api/local-match','/api/local-brand-spend','/api/local-video-material-evidence'}


# Concurrent full-table scans through sqlite3.Row compete for the GIL on
# each row. Bound them per worker before opening a ledger transaction.
# Leave login, ad reads, single-line details, exports and all writes alone.
_scan_slot=threading.Lock()


def _large_read(env):
    if env.get('REQUEST_METHOD')!='GET':
        return False
    path=env.get('PATH_INFO')
    if path in ('/api/local-match','/api/local-wms','/api/local-stats'):
        return True
    if path not in ('/api/sales-desk','/api/trade/orders'):
        return False
    try:
        query=parse_qs(env.get('QUERY_STRING',''),max_num_fields=80)
    except ValueError:
        return False
    view=query.get('view',[''])[0]
    term=query.get('q',[''])[0].strip()
    if view=='crosscheck' and (len(term)>=15 and term.isdigit() or term.upper().startswith('XPX') and len(term)>10):
        return False
    return view in ('source','my_products','crosscheck','evidence')


def _attach_price(payload, book):
    """Use a confirmed local sale as a suggestion only, never change a booked line."""
    # A later reassignment must not even display an unrelated customer's
    # evidence as the current line's reference.
    row=payload['live']['row']
    h=payload.get('suggestion')
    for f in (h or {},payload.get('assignment') or {},payload.get('line') or {}):
        if not customer_price_book.aligned(f,row,book):
            return
    payload['customer_price_book']=book
    if book['state']!='match' or not h or payload.get('line') or payload['live'].get('stale'):
        return
    if h.get('sale') not in (None,book['sale']):
        book['state']='difference'
    if not customer_price_book.suggestible(h,row,book):
        return
    h.update(sale=book['sale'])
    h['sources']['sale']=book['evidence'] if book.get('source')=='jackyun' else '客户价格档案 #'+str(book['revision'])
    book['suggested']=True


def mount(application,source):
    import server, staff_modules
    def run(env,respond):
        if not _large_read(env):
            return dispatch(env,respond)
        # Avoid starving a report behind slower readers. Fall back to
        # normal authenticated dispatch rather than manufacturing a 503.
        if not _scan_slot.acquire(timeout=8):
            return dispatch(env,respond)
        try:
            return dispatch(env,respond)
        finally:
            _scan_slot.release()

    def dispatch(env, respond):
        path=env['PATH_INFO']
        def result(status, data):
            raw=server.json_bytes(data)
            respond(status,[('Content-Type','application/json; charset=utf-8'),('Cache-Control','private, no-store'),
               ('Content-Length',str(len(raw))),('X-Content-Type-Options','nosniff')])
            return [raw]

        # Reject every method before delegation, including a POST that might
        # otherwise fall through to a production handler sharing the same path.
        if path == auto_review.PATH:
            return result(*auto_review.handle(env, source))
        if path in LOCAL_ADMIN_REPORTS and (full_runtime.enabled() or env.get('REQUEST_METHOD')!='GET' or
                os.getenv('ERP_FULL_SUITE')=='1' or os.getenv('ERP_LOCAL_CONTEXT')!='acceptance'
                or env.get('REMOTE_ADDR')!='127.0.0.1'):
            return result('403 Forbidden',dict(error='仅限本机验收'))
        if path not in (distribution.PATH,local_books.PATH,local_owner_review.PATH,customer_price_book.PATH) and (env.get('REQUEST_METHOD')!='GET' or path not in ROUTES|{'/api/trade/orders','/api/sales-desk'}):
            return application(env,respond)

        if path==distribution.PATH:
            return result(*distribution.handle(env,source))

        if path==customer_price_book.PATH:
            if full_runtime.enabled() or os.getenv('ERP_LOCAL_CONTEXT')!='acceptance':
                return result('403 Forbidden',dict(error='仅限本机验收'))
            return result(*customer_price_book.handle(env,source))

        if path==local_books.PATH:
            return result(*local_books.handle(env))

        if path==local_owner_review.PATH:
            if not full_runtime.available():
                return result('403 Forbidden',dict(error='仅限工作台管理员'))
            if env.get('REQUEST_METHOD')!='POST':
                return result('405 Method Not Allowed',dict(error='仅用于确认销售负责人'))
            with closing(server.connect()) as db:
                who=server.session(db,env)
                if not who or who['role']!='admin' or who['ad_scoped'] or staff_modules.selection(db,who) is not None:
                    return result('403 Forbidden',dict(error='仅限工作台管理员'))
            return result(*local_owner_review.handle(env,source))

        with closing(server.connect()) as db:
            who=server.session(db,env)
            allowed=(full_runtime.available() and who and who['role']=='admin'
                     and not who['ad_scoped'] and staff_modules.selection(db,who) is None)
        if path in LOCAL_ADMIN_REPORTS and (not allowed or who['name']!='localadmin' or server.ai_reader(who)):
            return result('403 Forbidden',dict(error='仅限本机验收管理员'))
        if not allowed:
            if path in ROUTES:
                return result('403 Forbidden',dict(error='仅限工作台管理员'))
            return application(env,respond)
        try:
            query=parse_qs(env.get('QUERY_STRING',''),keep_blank_values=True,max_num_fields=80)
            if any(len(v)!=1 for v in query.values()):
                raise ValueError
            args={k:v[0] for k,v in query.items()}
            report_source=source
            if path in ('/api/local-wms','/api/local-match','/api/local-stats') and args.get('history')=='1':
                args.pop('history')
                report_source=full_runtime.history()
                if not report_source:raise ValueError
            if (path in ('/api/local-match','/api/local-wms','/api/local-brand-spend') and full_runtime.enabled()
                    and env.get('REQUEST_METHOD')=='GET'):
                import suite_reports
                ready=suite_reports.cached(report_source,path,args)
                if ready is not None:
                    return result('200 OK',ready)
            if path in EXTENSIONS:
                doc=EXTENSIONS[path](report_source.parent,report_source,args)
                if report_source!=source:doc.pop('owner_review',None)
                return result('200 OK',doc)
            if path=='/api/local-brand-spend':
                if args: raise ValueError
                return result('200 OK',local_qc_reports.brand_spend(source.parent))
            if path=='/api/local-video-material-evidence':
                return result('200 OK',local_video_materials.report(source.parent,args))
            if path=='/api/local-wms':
                return result('200 OK',local_wms.read(report_source,args))
            if path=='/api/local-match':
                doc=local_match.read(report_source,args)
                if not full_runtime.enabled() and (report_source.parent/'usage.sqlite3').is_file():
                    from qa import jky_budget
                    try:doc['budget']=jky_budget.budget(report_source.parent)
                    except (OSError,sqlite3.Error):doc['budget']=None
                return result('200 OK',doc)
            view=args.get('view','')
            if not full_runtime.enabled() and path=='/api/trade/orders' and view=='settlement' and args.get('source')=='jackyun':
                return result('200 OK',local_match.read_settlement(source,args))
            if not (path=='/api/trade/orders' and not view and args.get('source')=='jackyun'
                or path=='/api/sales-desk' and view in ('source','line')):
                return application(env,respond)
            def snapshot_stamp():
                order=local_wms._identity(source)
                return order,local_wms._legacy_identity(order[0])
            stamp=snapshot_stamp()
            captured=[]
            body=b''.join(application(dict(env,HTTP_ACCEPT_ENCODING='identity'),lambda status,h:captured.append((status,h))))
            status,headers=captured[0]
            if status.startswith('200'):
                original=json.loads(body)
                if view=='line':
                    live=original.get('live') or {}
                    if live.get('row'):
                        row=live['row']
                        local_wms.decorate(source,[row],live.get('observed_at'))
                        with local_wms._open(source) as index:
                            row['platform_after'],row['platform_invoice_hold']=platform_after.order_evidence(row,source.parent,index)
                        if (row.get('line_id') and not full_runtime.enabled()
                                and os.getenv('ERP_LOCAL_CONTEXT')=='acceptance'):
                            with closing(server.connect()) as db:
                                db.execute('PRAGMA query_only=ON')
                                book=customer_price_book.lookup(source,db,row['line_id'])
                            if book:
                                _attach_price(original,book)
                else:
                    page=original.get('snapshot',original)
                    local_wms.decorate(source,page.get('rows',[]),page.get('observed_at'))
                if snapshot_stamp()!=stamp:
                    return result('409 Conflict',dict(error='订单或物流快照刚刚更新，请刷新后重试'))
                body=server.json_bytes(original)
                headers=[(k,v) for k,v in headers if k.lower()!='content-length']+[('Content-Length',str(len(body)))]
            respond(status,headers)
            return [body]
        except (ValueError,TypeError,KeyError,OverflowError):
            return result('400 Bad Request',dict(error='请检查筛选条件或业务数据范围'))
        except (OSError,sqlite3.Error):
            return result('503 Service Unavailable',dict(error='业务快照无法读取'))
    return run
