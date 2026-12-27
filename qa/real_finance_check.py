"""Offline end-to-end replay using original evidence, never the rehearsal fixtures.

Run python3 -B -m qa.real_finance_check in a dedicated process. Only summary
counts leave the temporary workspace. No original DB is opened for writing.
The optional finance-originals.json is a *projection* of source documents,
not permission to manufacture missing titles, amounts, mappings or intent.
Its shape is exercised in test_real_finance_check.py. All amounts are CNY cents.
"""
import argparse
from collections import Counter
from contextlib import closing, contextmanager
import json
import os
from pathlib import Path
import secrets
import tempfile
from unittest.mock import patch

import jky_goods_brand
import server
import source_calibration as calibration
from qa import (customer_price_book as book, finance_rehearsal as tools,
                invoice_web_screen as screen, local_jky_erp as app, sendable_review)
from qa.real_finance_evidence import FORMAT, IDENTITY, ORIGINALS, _inventory, _json, _request_fields, _scan
from qa.full_ledger_flow import SALES, require

@contextmanager
def _workspace(source):
    """Copy a closed snapshot, never credentials, persistent ledgers or sessions."""
    require(source.name in ('orders-partial.sqlite3','orders-six.sqlite3','orders.sqlite3','orders-month.sqlite3'),
            'unexpected order file')
    require(not any(os.path.lexists(str(source)+s) for s in ('-journal','-wal','-shm')), 'orders not closed')
    with tempfile.TemporaryDirectory(prefix='hexu-originals-') as tmp:
        root = Path(tmp).resolve()
        folder = root / 'data' / 'jky-private'
        folder.mkdir(mode=0o700, parents=True)
        path = folder / source.name
        before = _inventory(source)
        require(source.name in before and 'quote-web.json' in before, 'orders / web evidence missing')
        for name, fingerprint in before.items():
            require(tools._copy(source.with_name(name), folder) == fingerprint, 'source changed')
        if screen.FILE in before:
            # The refund warning index is bound to filesystem identity. First
            # validate the source binding; switch only the copies' inode IDs.
            target = folder / screen.FILE
            data = _json(target)
            require(data['bound'] == screen._bound(source), 'refresh the web refund screen')
            data['bound'] = screen._bound(path)
            target.write_text(json.dumps(data, ensure_ascii=False))
        require(_inventory(source)==before,'source changed during copy')
        frozen = _inventory(path)
        with patch.object(app,'ROOT',root), patch.object(app,'ORDER_FILE',path.name), \
             patch.object(calibration,'ROOT',folder), patch.object(jky_goods_brand,'ROOT',folder), \
             patch.object(tempfile,'tempdir',str(root)), \
             app.workspace(keep=False,full=True,separate=True) as password:
            ledger = Path(os.environ['ERP_DB']).resolve()
            require(root in ledger.parents and path == app.private_orders() and ledger != path
                    and os.environ['ERP_LOCAL_CONTEXT']=='acceptance'
                    and os.getenv('ERP_FULL_SUITE')!='1','isolation failed')
            with closing(server.connect()) as db:
                for table in ('sd_lines','sd_titles','sd_changes'):
                    require(not db.execute(f'SELECT 1 FROM {table} LIMIT 1').fetchone(), 'nonempty ledger')
            with patch.object(server,'application',app.local_app(10180,full=True)):
                yield path, tools._login(app.FULL_USER,password,'admin')
        require(not ledger.exists() and frozen==_inventory(path) and before==_inventory(source),
                'inputs changed or ledger not removed')


def _seller(admin,owner,number):
    """One temporary, owner-scoped session per salesperson, never a shared pool."""
    login='qa-sales-'+str(number)
    password=secrets.token_urlsafe(20)
    admin('/api/staff/credentials',dict(username=login,password=password,operation='create',role='sales'))
    member,=[s for s in admin('/api/staff')['rows'] if s['name']==login]
    admin('/api/staff/modules',dict(username=login,version=member['version'],
                                     sales_scope=dict(owner=owner,platforms=[])))
    return tools._login(login,password,'sales')


def _probes(rows,limit):
    # Exercise distinct real orders. Include a second missing-field path
    # where possible, then prefer the most complete raw evidence.
    categories={}
    others=[]
    seen=set()
    def completeness(row):
        return tuple(bool(row[k]) for k in ('source_client','sku','source_platform','source_sale_unit_cents'))
    for row in sorted(rows,key=completeness,reverse=True):
        if row['order_no'] in seen:
            continue
        seen.add(row['order_no'])
        dims=completeness(row)[:3]
        if dims in categories:
            others.append(row)
        else:
            categories[dims]=row
    return (list(categories.values())+others)[:min(3,limit)]


def _incomplete_price(row,doc):
    # Use the ERP's live signature and only original fields. In particular
    # a store/channel label is not a platform and a remainder is not supply.
    data=dict(action='line',version=doc['version'],line_id=row['line_id'],signature=doc['live']['signature'])
    for key,field in (('client','source_client'),('sku','sku'),('brand','source_brand'),('platform','source_platform')):
        if book._id(row[field]) and len(row[field])<=120:
            data[key]=row[field]
    if type(row['source_sale_unit_cents']) is int and row['source_sale_unit_cents']>0:
        data['sale']=row['source_sale_unit_cents']
    return data


def _whole_batch(prepared,limit):
    """Do not cut a multi-line order in half at the cap of an isolated replay."""
    batches={}
    for item in prepared:
        batches.setdefault(item[0]['order_no'],[]).append(item)
    selected=[]
    for entries in batches.values():
        if len(selected)+len(entries)<=limit:
            selected.extend(entries)
    return selected


def _exercise(admin,prepared,rows,limit):
    fin_user=tools._user(admin,'finance')
    def pending():
        return fin_user(SALES+'?view=invoice_summary')['counts']['pending']['count']
    def detail(key):
        return admin(SALES+'?view=line&line_id='+key)
    require(pending()==0,'nonempty invoice queue')
    rejected=Counter()
    tested=stale=sent=0
    for row in _probes(rows,limit):
        doc=detail(row['line_id'])
        require(not doc.get('line') and all(doc['live']['row'][k]==row[k] for k in IDENTITY),
                'live row differs from evidence')
        # Negative probes against the real application, with no placeholder
        # amount, invoice type, tax ID, or title. The transaction must abort.
        attempt=admin(SALES,dict(action='invoice_request',version=doc['version'],
                                 entries=[dict(line_id=row['line_id'])]),expected=400)
        require('先核价登记' in attempt['error'],'unpriced request not blocked')
        body=_incomplete_price(row,doc)
        attempt=admin(SALES,body,expected=400)
        if doc['live']['stale']:
            require('24 小时' in attempt['error'] or '快照' in attempt['error'] or '采集' in attempt['error'],
                    'stale source not blocked')
        else:
            field,label=next((k,v) for k,v in [('client','客户'),('sku','SKU'),('platform','销售平台'),
                                                ('supply','供货单价')] if k not in body)
            require(attempt['error'].startswith(label),'missing price evidence not blocked')
            rejected[field]+=1
        after=detail(row['line_id'])
        require(not after.get('line') and after['version']==doc['version'],'rejected price changed the order')
        tested+=1
        stale+=int(doc['live']['stale'])
    require(not pending(),'unpriced probes entered finance')
    with closing(server.connect()) as db:
        probe_changes=sum(db.execute(f'SELECT COUNT(*) FROM {table}').fetchone()[0]
                          for table in ('sd_changes','sd_lines','sd_titles'))
        require(probe_changes==0,'rejected probe was recorded as a completed change')
    sellers={}
    for row,link,req,inv in _whole_batch(prepared,limit):
        req=_request_fields(req)
        require(req is not None,'invalid invoice request evidence')
        key=row['line_id']
        owner=row['source_salesperson']
        if owner not in sellers:
            sellers[owner]=_seller(admin,owner,len(sellers)+1)
        sale=sellers[owner]
        def post(action,**data):
            return fin_user(SALES,dict(action=action,line_id=key,version=detail(key)['version'],**data))
        first=detail(key)
        require(not first['live']['stale'] and not first.get('line') and not first['live']['row'].get('platform_invoice_hold')
                and all(first['live']['row'][k]==row[k] for k in IDENTITY)
                and first['source_calibration']['purchase_state']=='verified'
                and first['source_calibration']['purchase']==link,'purchase / source changed')
        post('line',client=row['source_client'],brand=row['source_brand'],platform=row['source_platform'],
             sku=row['sku'],sale=row['source_sale_unit_cents'],supply=calibration._cost(link['unit_price']),
             signature=first['live']['signature'],confirm_variance=False,note=link['evidence_ref'])
        saved=detail(key)
        require(saved['totals']['net']==row['sale_cents'] and saved['totals']['supply_total']==inv['in_amount']
                and not sendable_review._variance(saved['line']),'price mismatch')
        post('incoming_invoice',**inv)
        require(detail(key)['source_calibration']['purchase_flow']['invoice']['state']=='linked','unverified incoming')
        doc=detail(key)
        def titles(doc):
            return [t for t in doc['titles'] if t['client']==row['source_client']
                    and t['title']==req['title'] and t['tax']==req['tax']]
        matches=titles(doc)
        if not matches:
            post('title',title=req['title'],tax=req['tax'])
            doc=detail(key)
            matches=titles(doc)
        require(len(matches)==1,'invoice title not uniquely bound to this client')
        title=matches[0]
        sale(SALES,dict(action='invoice_request',version=doc['version'],entries=[
             dict(line_id=key,title_id=title['id'],kind=req['kind'],note=req['evidence_ref'])]))
        sent+=1
        require(pending()==sent,'finance inbox mismatch')
    with closing(server.connect()) as db:
        saved=[json.loads(r[0]) for r in db.execute('SELECT payload FROM sd_lines')]
        require(len(saved)==sent and all(row['invoice_request']['status']=='pending' and
                not row.get('invoice') and not row.get('receivable') for row in saved),'ledger check failed')
    return dict(read_details=tested,stale_details=stale,rejected_unpriced=tested,rejected_stale=stale,
                rejected_incomplete=sum(rejected.values()),rejection_fields=dict(rejected),probe_changes=probe_changes,
                priced=len(saved),sent=sent,pending=pending())


def run(source=tools.PRIVATE/tools.ORDERS,start=None,end=None,limit=5):
    require(type(limit) is int and 1<=limit<=20,'limit must be 1..20')
    with patch('socket.socket.connect',side_effect=AssertionError('network disabled')) as connect, \
         patch('socket.getaddrinfo',side_effect=AssertionError('DNS disabled')) as dns:
        with _workspace(Path(source).absolute()) as (path,admin):
            result,prepared,rows=_scan(path,start,end,trial=True)
            with closing(server.connect()) as db:
                db.execute('PRAGMA query_only=ON')
                prices=book.report(path,db,result['start'],result['end'])
                result['price_book']={k:prices[k] for k in (*book.SAFE,'group_count')}
                live=sendable_review.read(path,db,result['start'],result['end'])
                result['empty_ledger_preflight']={k:live[k] for k in ('sendable_orders','finance_ready_orders')}
            result['isolated_trial']=_exercise(admin,prepared,rows,limit)
        require(not connect.called and not dns.called,'unexpected network attempt')
    return result


if __name__=='__main__':
    cli=argparse.ArgumentParser(description='Private disposable replay. No changes to source or ERP.')
    cli.add_argument('--orders',type=Path,default=tools.PRIVATE/tools.ORDERS,
                     help='Private Jackyun SQLite order snapshot. Sibling evidence files are read only.')
    cli.add_argument('--start')
    cli.add_argument('--end')
    cli.add_argument('--limit',type=int,default=5)
    args=cli.parse_args()
    try:
        print(json.dumps(run(source=args.orders,start=args.start,end=args.end,limit=args.limit),ensure_ascii=False,indent=2))
    except tools.CheckFailed as exc:
        raise SystemExit(f'STOP {exc}') from None
    except Exception as exc:
        raise SystemExit('STOP '+type(exc).__name__+'; verify the private input snapshots') from None
