"""Read-only selection for the local agent. Writes remain in the original desks."""
from collections import Counter
from contextlib import closing
import json
import sqlite3

import invoice_meta,invoice_need
from qa import agent_tasks,catalog_prices
import jky_goods_brand
import order_snapshot as snap
import sales_desk
import server
from qa import local_wms


def selection(db,path,scope,brand,quotes=(),alerts=None):
    catalog=jky_goods_brand.cache(path.parent)
    tasks=agent_tasks.waiting(db)
    todo=0
    alerted=0
    exceptions=Counter()
    counts=Counter()
    matches=[]
    missing=0
    with closing(sqlite3.connect(path.as_uri()+'?mode=ro&immutable=1',uri=True)) as src:
        src.row_factory=sqlite3.Row
        src.execute('PRAGMA trusted_schema=OFF')
        info=src.execute('SELECT * FROM snapshot').fetchone()
        snap._window(info['start'],info['end'],info['observed_at'])
        if not 0<=info['size']<=snap.MAX_LINES or info['size']!=src.execute('SELECT count(*) FROM lines').fetchone()[0]:
            raise ValueError('吉客云原单范围发生变化')
        cols=snap.line_columns(info['format'])
        cursor=src.execute('SELECT '+cols+' FROM lines ORDER BY ordered_at DESC,order_no,line_id')
        while True:
            block=[dict(row) for row in cursor.fetchmany(400)]
            if not block:
                break
            visible=set(scope.visible(db,block)) if scope is not None else None
            for row in block:
                if visible is not None and row['line_id'] not in visible:
                    continue
                name,_,conflict=jky_goods_brand.project(row,catalog)
                if not name or conflict:
                    missing+=1
                    exceptions[(row['sku'],row['goods_name'],row['spec'])]+=1
                else:
                    counts[name]+=1
                flagged=bool(alerts and row['line_id'] in alerts and name and not conflict)
                alerted+=int(flagged)
                assigned=bool(tasks) and (row['line_id'],invoice_need._identity(row)) in tasks
                todo+=int(assigned)
                if (brand=='@alerts' and flagged or brand=='@quotes' and row['line_id'] in quotes or brand=='@tasks' and assigned or brand=='@exceptions' and (not name or conflict)
                    or brand and brand not in ('@tasks','@exceptions','@quotes','@alerts') and name==brand and not conflict):
                    matches.append(snap._checked_row(row))
    return dict(alerted=alerted,brands=counts.most_common(),missing=missing,todo=todo,groups=len(exceptions),observed=info['observed_at']),matches


def read(path,auth,payload):
    user,scope=auth
    brand=payload.get('brand','')
    if set(payload)-{'batch','brand'} or payload.get('batch')!='brand' or not isinstance(brand,str) or len(brand)>180:
        raise server.ResponseError(400,'请选择品牌')
    from qa.sales_catalog import fingerprints
    stamp=local_wms._identity(path),fingerprints(path)
    if not stamp[1]:
        raise server.ResponseError(409,'无法校验订单和报价，请重新筛选')
    with closing(server.connect()) as db:
        db.execute('BEGIN')
        admin=user['role']=='admin' and scope is None
        if brand=='@quotes' and not admin:
            raise server.ResponseError(403,'仅管理员可核对报价')
        report=catalog_prices.read(path)
        refs=report.get('lines',{})
        quotes={k for k,v in refs.items() if v.get('suggestions')} if admin else set()
        alerts={k:v['nameAlert'] for k,v in refs.items() if v.get('nameAlert')}
        out,rows=selection(db,path,scope,brand,quotes,alerts)
        if admin and report:
            out.update(quoteSheets=report.get('quoteSheets'),quoteChecks=report['counts'].get('已核对客户编码',0),quoteCoverage=report['counts'].get('有效报价覆盖商品行',0),quoteCount=len(quotes),referenceCount=report['counts'].get('正数参考价',0),priceDate=report['observed_at'][:10])
        out.update(brand=brand,lines=[],version=db.execute('SELECT coalesce(max(id),0) FROM sd_changes').fetchone()[0])
        rights=sales_desk._rights(user)
        pending=agent_tasks.waiting(db)
        for start in range(0,len(rows),50):
            part=rows[start:start+50]
            meta=invoice_meta.read(db,user,rights,{'ids':json.dumps([r['line_id'] for r in part])})
            by_id={r['line_id']:r for r in meta['items']+meta['unpriced']}
            for row in part:
                item=by_id.get(row['line_id'],{})
                # Never return the upstream invoice, titles or pricing evidence.
                safe={k:item[k] for k in ('status','invoice_need','invoice_kind','qty','net','hold','need_lock') if k in item}
                safe['titles']=[{'has_tax':any(t['has_tax'] for t in item['titles'])}] if item.get('titles') else []
                source={k:row[k] for k in ('line_id','order_no','web_order_no','goods_name','status','sku','qty','sale_cents','ordered_at','status_name')}
                source['transferred']=bool(pending) and (row['line_id'],invoice_need._identity(row)) in pending
                source['spec']=row['spec']
                if row['line_id'] in alerts:
                    source['nameAlert']=alerts[row['line_id']]
                if admin and row['line_id'] in refs:
                    evidence=refs[row['line_id']]
                    source['exception']=evidence.get('exception')
                    if evidence.get('suggestions'):
                        source['offers']=evidence['suggestions']
                        source['orderPrice']=row['source_sale_unit_cents']
                    if evidence.get('reference'):
                        source['prices']=evidence['reference']
                        source['priceUnit']=evidence.get('unit')
                out['lines'].append(dict(source=source,item=safe if item else None))
    if stamp!=(local_wms._identity(path),fingerprints(path)):
        raise server.ResponseError(409,'原单刚刚更新，请重新筛选')
    return out
