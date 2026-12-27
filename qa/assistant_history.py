"""Private, durable history in the active local ledger. No session secrets or raw files."""
import json
import secrets
from contextlib import closing

import server


def initialize(db):
    db.execute("""CREATE TABLE IF NOT EXISTS assistant_history(
        seq INTEGER PRIMARY KEY AUTOINCREMENT, owner TEXT NOT NULL,
        token TEXT NOT NULL UNIQUE, question TEXT NOT NULL, entry TEXT NOT NULL,
        starred INTEGER NOT NULL DEFAULT 0, created TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP)""")
    db.execute("""CREATE INDEX IF NOT EXISTS assistant_recent
        ON assistant_history(owner,seq DESC)""")
    db.execute("""CREATE INDEX IF NOT EXISTS assistant_stars
        ON assistant_history(owner,starred,seq DESC)""")


def identity(auth):
    user, scope = auth
    return json.dumps([user['id'],user['name'],user['role'],
        None if scope is None else [scope.owner,sorted(scope.platforms),scope.pooled]],
        ensure_ascii=False)


def history(auth,action='list',key='',entry=None,*,before=0,stars=False,search=''):
    owner=identity(auth)
    if (type(before) is not int or not 0<=before<2**63 or type(stars) is not bool
            or not isinstance(search,str) or len(search)>160 or not isinstance(key,str)):
        raise ValueError('请重新打开历史')
    with closing(server.connect()) as db, db:
        if action=='save':
            token=secrets.token_hex(16)
            db.execute('INSERT INTO assistant_history(owner,token,question,entry) VALUES(?,?,?,?)',
                (owner,token,entry['text'],json.dumps(entry,ensure_ascii=False)))
            return token
        if action=='clear':
            db.execute('DELETE FROM assistant_history WHERE owner=? AND starred=0',(owner,))
        elif action!='list':
            if action=='get':
                row=db.execute('SELECT entry FROM assistant_history WHERE owner=? AND token=?',(owner,key)).fetchone()
                if row:return json.loads(row[0])
            elif action in ('star','delete'):
                sql=('UPDATE assistant_history SET starred=1-starred' if action=='star'
                     else 'DELETE FROM assistant_history')
                if db.execute(sql+' WHERE owner=? AND token=?',(owner,key)).rowcount:
                    return {'ok':True}
            raise server.ResponseError(409,'记录不存在或权限已变更')
        params=[owner,before or 2**63-1]
        sql="""SELECT seq,token,question,starred,created FROM assistant_history
               WHERE owner=? AND seq<?"""
        if stars:sql+=' AND starred=1'
        if search.strip():
            sql+=' AND instr(question,?)>0'
            params.append(search.strip())
        rows=db.execute(sql+' ORDER BY seq DESC LIMIT 31',params).fetchall()
        return dict(history=[dict(id=r[1],text=r[2],star=bool(r[3]),created=r[4]+'Z')
                             for r in rows[:30]],before=rows[29][0] if len(rows)>30 else 0)
