"""Local management attribution; deliberately not a salesperson data-access grant."""
from contextlib import closing
import hmac
import sqlite3

import order_snapshot as snap
import sales_desk
import sales_evidence
from qa import local_wms

PATH='/api/local-owner-review'
SCHEMA="""CREATE TABLE IF NOT EXISTS local_owner_review(
  revision INTEGER PRIMARY KEY, line_id TEXT NOT NULL, source_signature TEXT NOT NULL,
  owner TEXT NOT NULL, evidence TEXT NOT NULL, actor INTEGER NOT NULL, actor_name TEXT NOT NULL,
  created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP)"""


def latest(db):
    if db is None or not db.execute("SELECT 1 FROM sqlite_master WHERE name='local_owner_review' AND type='table'").fetchone():
        return {}
    return {line:dict(revision=rev,token=token,owner=owner,evidence=evidence,actor=actor,created_at=created)
            for rev,line,token,owner,evidence,actor,created in db.execute("""
                SELECT revision,line_id,source_signature,owner,evidence,actor_name,created_at
                FROM local_owner_review
                WHERE revision IN (SELECT max(revision) FROM local_owner_review GROUP BY line_id)""")}


def effective(row, approved, saved, known):
    explicit=known((approved.get('attribution') or {}).get('owner'),row.get('source_salesperson'),'')
    if explicit:
        return explicit,'confirmed'
    if saved and hmac.compare_digest(saved['token'],snap.prefill_signature(row)):
        return saved['owner'],'reviewed'
    return '','stale' if saved else 'pending'


def choices(db):
    if db is None:
        return []
    # The local report's read-only connection uses tuple rows, so avoid staff_list's row factory.
    return sorted({name for name, in db.execute("""SELECT COALESCE(s.owner,u.name)
        FROM erp_users u JOIN erp_job_roles j ON j.user_id=u.id
        LEFT JOIN staff_sales_scopes s ON s.user_id=u.id
        WHERE u.role='editor' AND j.job='sales'
        AND NOT EXISTS (SELECT 1 FROM staff_ad_scopes a WHERE a.user_id=u.id AND a.restricted=1)
        AND NOT EXISTS (SELECT 1 FROM erp_disabled_users d WHERE d.user_id=u.id)""")
        if isinstance(name,str) and name.strip() and name.isprintable() and len(name)<=120})


def handle(env,path):
    import server, staff_modules
    from qa import local_stats,local_sales_attribution
    try:
        server.verify_origin(env)
        body=server.parse_json(env)
        if not isinstance(body,dict) or set(body)!={'line_id','token','owner','evidence','revision','confirmed'} or body['confirmed'] is not True:
            raise ValueError('请确认有可追溯的负责人依据')
        key=sales_desk._id(body)
        owner,proof,token,rev=(body[k] for k in ('owner','evidence','token','revision'))
        if (not isinstance(owner,str) or not 1<=len(owner)<=120
          or not isinstance(proof,str) or not proof.strip() or len(proof)>180 or not proof.isprintable()
          or not isinstance(token,str) or len(token)!=64 or type(rev) is not int or rev<0):
            raise ValueError('请填写有效负责人和确认依据')
        ident=local_wms._identity(path)
        with closing(server.connect()) as db,db:
            # Recheck the live session in the same write transaction.
            db.execute('BEGIN IMMEDIATE')
            who=server.session(db,env)
            if (not who or who['role']!='admin' or who['ad_scoped'] or staff_modules.selection(db,who) is not None
                or not hmac.compare_digest(env.get('HTTP_X_CSRF_TOKEN','').encode(),who['csrf'].encode())):
                raise PermissionError
            if owner not in choices(db):
                raise ValueError('请选择当前启用并已授权的销售负责人')
            with closing(sqlite3.connect(ident[0].as_uri()+'?mode=ro&immutable=1',uri=True)) as source:
                source.row_factory=sqlite3.Row
                source.execute('PRAGMA trusted_schema=OFF')
                columns=snap.line_columns(source.execute('SELECT format FROM snapshot').fetchone()[0])
                current=source.execute('SELECT '+columns+' FROM lines WHERE line_id=?',(key,)).fetchone()
                if not current or current['status']!=sales_evidence.COMPLETED_STATUS:
                    raise ValueError('当前原单已不在已完成范围，请刷新后复核')
                row=dict(current)
                approved=sales_desk._load(db,key)
                if not approved or not snap.source_matches(approved.get('source'),row):
                    approved={}
            if not hmac.compare_digest(token,snap.prefill_signature(row)) or local_wms._identity(path)!=ident:
                raise ValueError('吉客云原单已变化，请刷新后重新核对')
            db.execute(SCHEMA)
            old=db.execute('SELECT revision FROM local_owner_review WHERE line_id=? ORDER BY revision DESC LIMIT 1',(key,)).fetchone()
            if rev!=(old[0] if old else 0):
                raise ValueError('已有新确认记录，请刷新后复核')
            owner_now,state=effective(row,approved,None,local_sales_attribution._label)
            if owner_now:
                raise ValueError('原单或已核准账单已有明确负责人，无需在待核队列登记')
            c=db.execute("""INSERT INTO local_owner_review(line_id,source_signature,owner,evidence,actor,actor_name)
                VALUES(?,?,?,?,?,?)""",(key,token,owner,proof.strip(),who['id'],who['name']))
            return '200 OK',dict(ok=True,revision=c.lastrowid,owner=owner)
    except PermissionError:
        return '403 Forbidden',dict(error='仅限本机验收管理员')
    except server.ResponseError as e:
        return f'{e.status} '+{400:'Bad Request',403:'Forbidden',415:'Unsupported Media Type'}.get(e.status,'Request Error'),dict(error=str(e))
    except (ValueError,KeyError,TypeError) as e:
        return '400 Bad Request',dict(error=str(e))
    except (sqlite3.Error,OSError):
        return '503 Service Unavailable',dict(error='本机原单或归属记录无法读取')
