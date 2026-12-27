import full_runtime
"""Private acceptance drafts. This endpoint never posts sales, cash or platform operations."""
from collections import defaultdict
from contextlib import closing
from datetime import date, datetime
from decimal import Decimal
import hmac
from http import HTTPStatus
import json
import math
import os
import sqlite3
from urllib.parse import parse_qs


PATH = '/api/local-book'
MAX_BYTES = 2 * 1024 * 1024
BOOKS = {'operations', 'accounts', 'modules', 'templates', 'metrics'}
MODULES = set('''catalog materials-bind platform-orders after-orders restock restock-all dispatch
    order-center order-rules dispatch-label ops-plan ops-tasks inbox incoming receipts ledger
    settle match ad-invoices profit results expenses ar-report fund-board fund-report templates
    indicators festival dashboard analysis volume product-metrics'''.split())
OPERATIONS = set('''产品管理 绑定产品辅料管理 平台订单 售后订单 补货建议 全平台补货建议 自发货管理
    订单管理 订单规则 订单标发 运营计划 运营待办'''.split())
OP_STRINGS = dict(id=600, feature=30, code=300, action=60, sku=240, goods_name=500, order_no=240,
                  title=80, material=300, material_name=800, created=19, day=10, priority=12,
                  status=120, warehouse=240, order_from=10, order_to=10, source_ref=64,
                  evidence=80, note=180, review=20, rule_id=600, unit=80, material_unit=80, material_ref=64)
ACCOUNT_STRINGS = dict(id=120, kind=16, party=100, day=10, ref=80, order=120, category=20,
                       note=160, brand=80, sourceId=120)
DIMS = {'client','brand','owner','platform'}
FIELDS = {'sale','orders','qty','lines','net','priced','gift'}


def initialize(db):
    if not full_runtime.available():
        raise ValueError('只在本机验收账套建立草稿表')
    db.execute('''CREATE TABLE IF NOT EXISTS local_draft_books(
        user_id INTEGER NOT NULL REFERENCES erp_users(id) ON DELETE CASCADE,
        book TEXT NOT NULL, revision INTEGER NOT NULL CHECK(revision>0), payload TEXT NOT NULL,
        PRIMARY KEY(user_id,book))''')


def _check(ok):
    if not ok:
        raise ValueError('请检查草稿内容')


def _text(value, limit, required=False):
    _check(isinstance(value,str) and len(value)<=limit and value.isprintable()
           and (not required or value.strip()))


def _date(value):
    _check(date.fromisoformat(value).isoformat()==value)


def _unique(rows, field):
    values=[r[field] for r in rows]
    _check(len(values)==len(set(values)))


def _accounts(rows):
    references, available = set(), {}
    used=defaultdict(int)
    for r in rows:
        _check(isinstance(r,dict) and set(r)==ACCOUNT_STRINGS.keys()|{'amount'})
        for key,limit in ACCOUNT_STRINGS.items():
            _text(r[key],limit,key in {'id','party','ref','category'})
        _check(r['kind'] in {'income','receipt','expense','adInvoice'})
        _check(type(r['amount']) is int and 0<r['amount']<=9999999999999)
        _date(r['day'])
        key=(r['kind'],r['ref'].strip().casefold())
        _check(key not in references)
        references.add(key)
        if r['kind']=='receipt':
            _check(r['sourceId'].strip() and r['order'].strip())
            used[r['sourceId']]+=r['amount']
        else:
            _check(not r['sourceId'])
        if r['kind']=='income':
            available[r['id']]=r
    _unique(rows,'id')
    # Newest-first UI lists normally put receipts before their source.
    for r in rows:
        if r['kind']=='receipt':
            origin=available.get(r['sourceId'])
            _check(origin and r['party']==origin['party'] and r['day']>=origin['day']
                   and used[r['sourceId']]<=origin['amount'])


def _operations(rows):
    required={'id','feature','code','action'}
    for r in rows:
        _check(isinstance(r,dict) and required<=r.keys()<=OP_STRINGS.keys()|{'qty','done'})
        for key in OP_STRINGS.keys() & r.keys():
            _text(r[key],OP_STRINGS[key],key in required)
        _check(r['feature'] in OPERATIONS)
        for key in ('day','order_from','order_to'):
            if r.get(key):
                _date(r[key])
        if r.get('created'):
            dt=datetime.fromisoformat(r['created'])
            _check(not dt.tzinfo and r['created'] in (dt.isoformat(timespec='minutes'), dt.isoformat(timespec='seconds')))
        if 'qty' in r:
            qty=r['qty']
            _check(type(qty) in (float,int) and 0.001<=qty<=999999 and math.isfinite(qty))
            if r['feature']=='绑定产品辅料管理':
                _check(Decimal(str(qty))*1000==int(Decimal(str(qty))*1000))
            else:
                _check(qty==int(qty))
        if 'done' in r:
            _check(type(r['done']) is bool)
    _unique(rows,'id')


def _reports(rows):
    _check(len(rows)<=30)
    for r in rows:
        _check(isinstance(r,dict) and set(r)=={'name','by','metric','query','formula'})
        _text(r['name'],32,True)
        _check(r['by'] in DIMS|{'sku','day','warehouse','status'} and r['metric'] in FIELDS)
        query=r['query']
        _check(isinstance(query,dict) and query.keys()<=DIMS|{'from','to','q'})
        for key,value in query.items():
            _text(value,240)
            if key in ('from','to') and value:
                _date(value)
        if query.get('from') and query.get('to'):
            _check(query['from']<=query['to'])
        formula=r['formula']
        _check(isinstance(formula,dict) and set(formula)=={'a','b','percent'}
               and formula['a'] in FIELDS and formula['b'] in FIELDS and type(formula['percent']) is bool)
    _unique(rows,'name')


def _validate(book,rows):
    _check(book in BOOKS and isinstance(rows,list) and len(rows)<=2000)
    if book=='accounts':
        _accounts(rows)
    elif book=='operations':
        _operations(rows)
    elif book=='modules':
        _check(len(rows)==len(set(rows)) and set(rows)<=MODULES)
    else:
        _reports(rows)


def _allowed(db,env):
    import server, staff_modules
    who=server.session(db,env)
    if (not full_runtime.available() or not who or who['role']!='admin'
            or who['ad_scoped'] or staff_modules.selection(db,who) is not None):
        raise server.ResponseError(403,'仅限工作台管理员')
    return who


def _read(db,uid,book):
    row=db.execute('SELECT revision,payload FROM local_draft_books WHERE user_id=? AND book=?',
                   (uid,book)).fetchone()
    if row is None:
        return dict(rows=[],version=0)
    rows=json.loads(row[1])
    _validate(book,rows)
    return dict(rows=rows,version=row[0])


def _write(db,env):
    import server
    _check(not env.get('QUERY_STRING'))
    server.verify_origin(env)
    data=server.parse_json(env,max_size=MAX_BYTES)
    _check(set(data)=={'book','rows','version'})
    book,rows,version=data['book'],data['rows'],data['version']
    _check(type(version) is int and 0<=version<2**53-1)
    _validate(book,rows)
    text=json.dumps(rows,separators=(',',':'),ensure_ascii=False,allow_nan=False)
    _check(len(text.encode('utf8'))<=MAX_BYTES)
    # Re-check permissions and the version inside the same SQLite write transaction.
    db.execute('BEGIN IMMEDIATE')
    who=_allowed(db,env)
    if not hmac.compare_digest(env.get('HTTP_X_CSRF_TOKEN','').encode(),who['csrf'].encode()):
        raise server.ResponseError(403,'请刷新后重试')
    uid=who['id']
    current=db.execute('SELECT revision,payload FROM local_draft_books WHERE user_id=? AND book=?',
                       (uid,book)).fetchone()
    if version!=(current[0] if current else 0):
        raise server.ResponseError(409,'其他窗口已修改记录，请刷新后再保存')
    if book=='operations':
        from qa.local_operations import validate_materials
        from qa.order_actions import validate_changes
        previous=json.loads(current[1]) if current else []
        validate_materials(rows,previous)
        validate_changes(rows,previous)
    db.execute('''INSERT INTO local_draft_books(user_id,book,revision,payload) VALUES(?,?,?,?)
        ON CONFLICT(user_id,book) DO UPDATE SET revision=excluded.revision,payload=excluded.payload''',
        (uid,book,version+1,text))
    return dict(rows=rows,version=version+1)


def handle(env):
    import server
    try:
        with closing(server.connect()) as db, db:
            who=_allowed(db,env)
            if env['REQUEST_METHOD']=='GET':
                query=parse_qs(env.get('QUERY_STRING',''),keep_blank_values=True,
                               max_num_fields=1,strict_parsing=True)
                _check(set(query)=={'book'} and query['book'][0] in BOOKS)
                result=_read(db,who['id'],query['book'][0])
            elif env['REQUEST_METHOD']=='POST':
                if not hmac.compare_digest(env.get('HTTP_X_CSRF_TOKEN','').encode(),who['csrf'].encode()):
                    raise server.ResponseError(403,'请刷新后重试')
                result=_write(db,env)
            else:
                raise server.ResponseError(403,'不允许此操作')
        return '200 OK',result
    except server.ResponseError as error:
        return f'{error.status} {HTTPStatus(error.status).phrase}',dict(error=error.message)
    except (ValueError,TypeError,KeyError,OverflowError,RecursionError):
        return '400 Bad Request',dict(error='请检查草稿字段、金额、关联关系或日期')
    except (sqlite3.Error,OSError):
        return '503 Service Unavailable',dict(error='账套暂不可用')
