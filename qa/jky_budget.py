"""Shared local Beijing-day request budget. No credentials or request parameters persisted."""
from contextlib import closing, contextmanager
import datetime as dt
import os
from pathlib import Path
import sqlite3
import sys

class Exhausted(RuntimeError):
    pass

@contextmanager
def ledger(root):
    root=Path(root)
    root.mkdir(parents=True,exist_ok=True,mode=0o700)
    path=root/'usage.sqlite3'
    if root.is_symlink() or root.stat().st_mode&0o077 or path.is_symlink():
        raise PermissionError('采集目录权限异常')
    fd=os.open(path,os.O_CREAT|os.O_RDWR|os.O_NOFOLLOW,0o600)
    os.close(fd)
    with closing(sqlite3.connect(path,timeout=10)) as db,db:
        db.execute('CREATE TABLE IF NOT EXISTS usage(day TEXT PRIMARY KEY, used INTEGER, stopped INTEGER)')
        db.execute('BEGIN IMMEDIATE')
        yield db

def today():
    return str(dt.datetime.now(dt.timezone(dt.timedelta(hours=8))).date())

def budget(root, *, action='status', floor=0, day=None, history=False):
    day=day or today()
    with ledger(root) as db:
        db.execute('INSERT OR IGNORE INTO usage VALUES(?,0,0)',(day,))
        used,stop=db.execute('SELECT used,stopped FROM usage WHERE day=?',(day,)).fetchone()
        if action=='reserve':
            if stop or used >= (180 if history else 270):
                raise Exhausted('当日采集预算不足，保留上次完整结果')
            used+=1
        elif action=='stop':
            stop=1
        elif action=='sync':
            used=max(used,floor)
        elif action!='status':
            raise ValueError('预算动作无效')
        db.execute('UPDATE usage SET used=?,stopped=? WHERE day=?',(used,stop,day))
    state='已停采' if stop or used>=270 else '预警' if used>=240 else '正常'
    if action!='status' and state!='正常':
        print(f'吉客云 {state} · 当日已知 {used}/300 次',file=sys.stderr)
    return dict(day=day,known=used,state=state,available=0 if stop else max(0,270-used),
                history=0 if stop else max(0,180-used))

def check(root,reply,day):
    if isinstance(reply,dict) and (str(reply.get('subCode'))=='0130020806' or
            any(s in str(reply.get('msg')) for s in ('最多调用','次数上限','额度用尽','额度不足'))):
        budget(root,action='stop',day=day)
        raise Exhausted('吉客云已报告调用上限')
    return reply
