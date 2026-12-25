"""Append-only notes shared by sales lines of one Jackyun order."""
import re
import sales_desk

PAGE = 25

def init(db):
    db.execute("""CREATE TABLE IF NOT EXISTS sd_order_notes (
        id INTEGER PRIMARY KEY, order_no TEXT NOT NULL, line_id TEXT NOT NULL,
        actor TEXT NOT NULL, note TEXT NOT NULL, request_id TEXT NOT NULL,
        created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
        UNIQUE(actor,request_id))""")
    db.execute('CREATE INDEX IF NOT EXISTS sd_order_thread ON sd_order_notes(order_no,id)')


def _order(db, data):
    key = sales_desk._id(data)
    stored = sales_desk._load(db, key)
    live = sales_desk._source(key)
    row = stored['source'] if stored else (live or {}).get('row')
    if not row or not row.get('order_no') or row.get('line_id') != key:
        raise ValueError('找不到对应销售单，请刷新订单')
    number = row['order_no']
    if live and live['row']['order_no'] != number:
        raise ValueError('原单编号发生变化，请先复核关联')
    return key, number


def handle(db, who, method, data):
    if not sales_desk._rights(who)['edit']:
        raise PermissionError
    key, number = _order(db, data)
    if method == 'GET':
        if set(data)-{'view','line_id','before'}:
            raise ValueError('备注查询条件有误')
        before = data.get('before','')
        if not isinstance(before, str) or not re.fullmatch('[0-9]{0,18}',before):
            raise ValueError('请重新打开订单备注')
        # A multi-line order can be split across salespeople or platforms.
        predicate = 'order_no=? AND line_id=?' if who['role']=='sales' else 'order_no=?'
        params = (number,key) if who['role']=='sales' else (number,)
        rows = [dict(r) for r in db.execute(f"""
            SELECT id, actor, note, datetime(created_at, '+8 hours') AS created
            FROM sd_order_notes WHERE {predicate} AND id<? ORDER BY id DESC LIMIT ?
        """, (*params,int(before) if before else 2**63-1,PAGE+1))]
        total = db.execute('SELECT count(*) FROM sd_order_notes WHERE '+predicate,params).fetchone()[0]
        return dict(order_no=number,rows=rows[:PAGE],total=total,
                    next_before=rows[PAGE-1]['id'] if len(rows)>PAGE else None)
    if method != 'POST' or set(data)-{'_actor','action','line_id','order_no','note','request_id'}:
        raise ValueError('请通过销售单新增备注')
    if data.get('order_no') != number:
        raise ValueError('当前订单已变更，请重新核实')
    rid = data.get('request_id')
    if not isinstance(rid,str) or not re.fullmatch('[a-zA-Z0-9_-]{16,80}',rid):
        raise ValueError('本次提交编号无效，请重新打开备注')
    note = data.get('note')
    if not isinstance(note,str) or len(note)>600 or not note.strip() or not note.replace('\n','').isprintable():
        raise ValueError('请填写 1 至 600 字的有效备注')
    note = note.strip()
    actor = who['name']
    prev = db.execute('SELECT * FROM sd_order_notes WHERE actor=? AND request_id=?',(actor,rid)).fetchone()
    if prev:
        if (prev['line_id'],prev['order_no'],prev['note']) != (key,number,note):
            raise ValueError('提交编号已使用，请刷新核对')
        return dict(ok=True,id=prev['id'],duplicate=True)
    added = db.execute('INSERT INTO sd_order_notes(order_no,line_id,actor,note,request_id) VALUES(?,?,?,?,?)',
                       (number,key,actor,note,rid))
    return dict(ok=True,id=added.lastrowid,duplicate=False)
