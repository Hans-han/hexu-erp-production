"""One-time host tool. Only password hashes go to the host via stdin."""
import json
import os
import re
import secrets
import sys
from pathlib import Path

import audit_log
import server

STAFF = {f'pilot{i:02}': ('operations' if i <= 3 else 'finance') for i in range(1,6)}

def prepare(folder):
    folder.mkdir(mode=0o700,exist_ok=False)
    passwords = {name: secrets.token_urlsafe(18) for name in STAFF}
    for name, value in passwords.items():
        server.check_user(name,value)
    for filename, content in [
            ('staff.json', {name:server.hash_password(v) for name,v in passwords.items()}),
            ('本机交付.txt', {name:dict(role=STAFF[name],password=v) for name,v in passwords.items()})]:
        with os.fdopen(os.open(folder/filename,os.O_WRONLY|os.O_CREAT|os.O_EXCL,0o600),'w') as f:
            json.dump(content,f,indent=2)

def apply(db, hashes):
    if not isinstance(hashes,dict) or hashes.keys()!=STAFF.keys() or any(
            not isinstance(h,str) or not re.fullmatch(str(server.HASH_ROUNDS)+r':[a-f0-9]{32}:[a-f0-9]{64}',h)
            for h in hashes.values()) or len(set(hashes.values()))!=len(STAFF):
        raise ValueError('请使用完整的试用账号清单')
    with db:
        db.execute('BEGIN IMMEDIATE')
        if not db.execute("SELECT 1 FROM erp_settings WHERE key='mode' AND value='production'").fetchone():
            raise ValueError('仅适用于正式账套')
        if not db.execute("""SELECT 1 FROM erp_users WHERE role='admin' AND
                             id NOT IN (SELECT user_id FROM erp_disabled_users)""").fetchone():
            raise ValueError('请先设置可用管理员')
        for name, job in STAFF.items():
            if db.execute('SELECT 1 FROM erp_users WHERE name=? COLLATE NOCASE',(name,)).fetchone():
                raise ValueError('账号已存在，整批取消，不重置密码')
            env={'PATH_INFO':'CLI internal_trial','erp.info':{'username':name,'role':job}}
            audit_log.identify(env,'主机 UID '+str(os.geteuid()))
            audit_log.begin(db,env)
            user=db.execute("INSERT INTO erp_users(name,password_hash,role) VALUES(?,?,'editor')",
                            (name,hashes[name])).lastrowid
            db.execute("INSERT INTO erp_job_roles VALUES(?,?)",(user,job))
            audit_log.finish(db,env,{'ok':True})
if __name__=='__main__':
    if len(sys.argv)==3 and sys.argv[1]=='prepare':
        prepare(Path(sys.argv[2]))
    elif sys.argv[1:]==['apply','CONFIRM-NEW-STAFF'] and server.dbpath().is_file():
        apply(server.connect(),json.load(sys.stdin))
    else:
        sys.exit('prepare NEW_PRIVATE_DIRECTORY 或 apply CONFIRM-NEW-STAFF < staff.json，须先核实目标库')
