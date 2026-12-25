import full_runtime
"""Authorize optional local admin reports and enrich the source response only after server validation."""
import json
import os
import sqlite3
from contextlib import closing
from urllib.parse import parse_qs
from qa import local_books,local_match,local_wms,local_qc_reports,local_stats,local_operations,local_platform_after as platform_after,local_video_materials,local_owner_review

EXTENSIONS={'/api/local-operations':local_operations.report,'/api/local-stats':local_stats.report}
ROUTES=set(EXTENSIONS)|{local_books.PATH,local_owner_review.PATH,'/api/local-wms','/api/local-match','/api/local-brand-spend','/api/local-video-material-evidence'}


def mount(application,source):
    import server, staff_modules
    def run(env, respond):
        path=env['PATH_INFO']
        if path not in (local_books.PATH,local_owner_review.PATH) and (env.get('REQUEST_METHOD')!='GET' or path not in ROUTES|{'/api/trade/orders','/api/sales-desk'}):
            return application(env,respond)

        def result(status, data):
            raw=server.json_bytes(data)
            respond(status,[('Content-Type','application/json; charset=utf-8'),('Cache-Control','private, no-store'),
               ('Content-Length',str(len(raw))),('X-Content-Type-Options','nosniff')])
            return [raw]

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
                return result('200 OK',local_match.read(report_source,args))
            view=args.get('view','')
            if not full_runtime.enabled() and path=='/api/trade/orders' and view=='settlement' and args.get('source')=='jackyun':
                return result('200 OK',local_match.read_settlement(source,args))
            if not (path=='/api/trade/orders' and not view and args.get('source')=='jackyun'
                or path=='/api/sales-desk' and view in ('source','line')):
                return application(env,respond)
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
                else:
                    page=original.get('snapshot',original)
                    local_wms.decorate(source,page.get('rows',[]),page.get('observed_at'))
                body=server.json_bytes(original)
                headers=[(k,v) for k,v in headers if k.lower()!='content-length']+[('Content-Length',str(len(body)))]
            respond(status,headers)
            return [body]
        except (ValueError,TypeError,KeyError,OverflowError):
            return result('400 Bad Request',dict(error='请检查筛选条件或业务数据范围'))
        except (OSError,sqlite3.Error):
            return result('503 Service Unavailable',dict(error='业务快照无法读取'))
    return run
