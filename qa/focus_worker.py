"""Durable, owner-scoped daily order reports. No browser session or model calls.

Run alongside the local workspace, or use python3 -m qa.focus_worker --once.
The standalone local mode finds only the existing private assistant ledger and
does not rotate user passwords. Real delivery is disabled in local mode.
"""
import argparse
from contextlib import closing, contextmanager
from datetime import datetime
import json
import logging
import os
from pathlib import Path
import sqlite3
import threading
import time
import uuid

import employee_delivery as delivery
import employee_feishu as feishu
import full_runtime
import server
import sales_scope
import trade
from qa import agent_brief, assistant_history, focus_archive

LOG = logging.getLogger(__name__)
PERIOD = 30
LEASE = 180
COLUMNS = {
    'channel': "TEXT NOT NULL DEFAULT 'inbox'",
    'binding': "TEXT NOT NULL DEFAULT ''",
    'state': "TEXT NOT NULL DEFAULT '等待检查'",
    'checked': "TEXT NOT NULL DEFAULT ''",
    'note': "TEXT NOT NULL DEFAULT ''",
    'preview': "TEXT NOT NULL DEFAULT ''",
    'lease': 'INTEGER NOT NULL DEFAULT 0',
    'attempt': "TEXT NOT NULL DEFAULT ''",
    'auto_archive': 'INTEGER NOT NULL DEFAULT 0',
    'archive_note': "TEXT NOT NULL DEFAULT ''",
    'archive_failures': 'INTEGER NOT NULL DEFAULT 0',
}
SQL = """SELECT w.*,h.question FROM focus_watch w JOIN assistant_history h USING(owner,token)"""


def initialize(db):
    present = {r[1] for r in db.execute('PRAGMA table_info(focus_watch)')}
    for col, spec in COLUMNS.items():
        if col not in present:
            db.execute(f'ALTER TABLE focus_watch ADD COLUMN {col} {spec}')
    db.execute('CREATE TABLE IF NOT EXISTS focus_worker(id INTEGER PRIMARY KEY, heartbeat INTEGER)')


def production():
    return full_runtime.automation()


def _target(db, user):
    # The acceptance process cannot see production bindings, sockets or keys.
    if user['role'] != 'admin':
        raise ValueError('当前岗位仅支持站内提醒')
    if not production():
        raise ValueError('本机仅可演练，未连接正式飞书')
    if not delivery.enabled():
        raise ValueError('请先启用个人飞书推送服务')
    try:
        return feishu.target(db, user)
    except (server.ResponseError, OSError, ValueError):
        raise ValueError('请先验证本人的飞书绑定') from None


def _can_preview(user):
    return user['role'] == 'admin' and os.getenv('ERP_LOCAL_CONTEXT') == 'acceptance'


def options(db, auth):
    beat = db.execute('SELECT heartbeat FROM focus_worker WHERE id=1').fetchone()
    note = ''
    try:
        _target(db, auth[0])
    except ValueError as err:
        note = str(err)
    return dict(workerAlive=bool(beat and 0 <= time.time() - beat[0] < 3*PERIOD),
                feishuReady=not note, feishuNote=note, previewReady=_can_preview(auth[0]),
                archiveReady=not production() and focus_archive.allowed(db,auth))


def choice(db, auth, data):
    send, preview = data.get('feishu', False), data.get('preview', False)
    if type(send) is not bool or type(preview) is not bool or (send and preview):
        raise ValueError('请选择一种接收方式')
    if set(data) - {'focus','ref','minimum','clock','feishu','preview','autoArchive'}:
        raise ValueError('定时任务仅支持发送给本人')
    if type(data.get('autoArchive',False)) is not bool:
        raise ValueError('请选择是否自动归档')
    if data.get('autoArchive') and (send or production() or not focus_archive.allowed(db,auth)):
        raise server.ResponseError(403,'自动归档需本机资料空间和订单导出权限')
    if send:
        return 'feishu', _target(db, auth[0])['binding_id']
    if preview:
        if not _can_preview(auth[0]):
            raise server.ResponseError(403,'仅限本机管理员演练')
        return 'preview', ''
    return 'inbox', ''


def current(db, owner):
    """Resolve a stored owner to the current active identity without minting a session."""
    from qa import jky_assistant
    uid = json.loads(owner)[0]
    row = db.execute("""SELECT u.id,u.name,
        CASE WHEN u.role='editor' THEN COALESCE(j.job,u.role) ELSE u.role END AS role,
        EXISTS(SELECT 1 FROM staff_ad_scopes WHERE user_id=u.id AND restricted=1) AS ad_scoped
        FROM erp_users u LEFT JOIN erp_job_roles j ON j.user_id=u.id
        WHERE u.id=? AND NOT EXISTS(SELECT 1 FROM portal_users WHERE user_id=u.id)
        AND NOT EXISTS(SELECT 1 FROM erp_disabled_users WHERE user_id=u.id)""", (uid,)).fetchone()
    if not row or row['ad_scoped']:
        return None
    user = dict(server.effective_staff(row))
    if not jky_assistant.allowed(db, user):
        return None
    scope = None
    if user['role'] == 'sales':
        scope = sales_scope.for_user(db, user, orders=True)
        if scope is None:
            return None
    auth = (user, scope)
    return auth if assistant_history.identity(auth) == owner else None


def card_for(report):
    """Only the ERP aggregate metrics, never rows, user prompts or model text."""
    card = report['card']
    metrics = card['metrics']
    labels = ['订单数','明细行','商品件数','已知销售额（元）']
    if [k for k,_ in metrics] != labels:
        raise ValueError('报表结构已改变')
    rows = []
    for key, n in metrics:
        if n is not None and type(n) not in (float,int):
            raise ValueError('指标不是数值')
        value = '未提供' if n is None else f'{n:,.2f}' if key == labels[-1] else f'{n:,}'
        rows.append({'k':key, 'v':value})
    # Last segment can be a free text search. Exclude it from outbound messages.
    source = ' · '.join(card['source'].split(' · ')[:4])
    note='按原单统计，含取消及售后，缺失日期不代表零。'
    coverage = card.get('coverage')
    if coverage:
        note = f"数据截至 {coverage['through']} · 缺金额 {coverage['missing']} 行。"+note
        if 'days' in coverage:
            note=f"日期覆盖 {coverage['days']}/{coverage['expected']} 天。"+note
    return dict(title='禾序 ERP · 订单定时报告',source=source, metrics=[], query={'offset':0},
                columns=[dict(key='k',label='指标',type='text'),dict(key='v',label='结果',type='text')],
                rows=rows, note=note,
                period_report=True,assistant_schedule=True)


def _receive(card):
    """Local-only sink for the same rendered Feishu payload."""
    payload = delivery.render(card)
    elements = payload['body']['elements']
    rows = next(e['rows'] for e in elements if e['tag']=='table')
    return '\n'.join([payload['header']['title']['content'],elements[0]['text']['content'],
                      *(r['v0']+'  '+r['v1'] for r in rows), card['note'],elements[-1]['text']['content']])


def _finish(db, key, now, state, note='', preview='', unread=False, retry=False, delay=PERIOD):
    db.execute("""UPDATE focus_watch SET state=?,note=?,preview=?,checked=?,seen=?,
               last_day=CASE WHEN ? THEN last_day ELSE ? END, lease=?,attempt=''
               WHERE owner=? AND token=? AND attempt=?""",
               (state,note,preview,now.strftime('%Y-%m-%d %H:%M:%S'),int(not unread),
                retry,now.date().isoformat(),int(time.time())+delay if retry else 0,*key))
    db.commit()


def _archive(db, key, now, actor, row, prepared):
    """Called with the claim and identity locked. Never retry a delivery."""
    day = now.date().isoformat()
    if production() or not focus_archive.allowed(db,actor):
        note = day+' · 资料空间或导出权限已变化，未归档'
    else:
        try:
            if prepared is None:
                raise ValueError('未能生成报表快照')
            focus_archive.store(actor[0], key[0], key[1], day, prepared)
            note = day+' · 已存入我的资料空间'
        except (sqlite3.Error, OSError, ValueError) as exc:
            LOG.warning('定时报告归档失败 (%s)',type(exc).__name__)
            failures = (row['archive_failures'] if row['checked'][:10]==day else 0)+1
            if failures < 3:
                db.execute('''UPDATE focus_watch SET archive_failures=?,archive_note=''
                              WHERE owner=? AND token=? AND attempt=?''',(failures,*key))
                _finish(db,key,now,'归档待重试',f'资料库暂不可用，稍后自动重试（{failures}/3）',
                        retry=True,delay=60*failures)
                return False
            note = day+' · 归档失败，请检查本机资料库及磁盘空间，可手动保存'
    db.execute('''UPDATE focus_watch SET archive_note=?,archive_failures=0
                  WHERE owner=? AND token=? AND attempt=?''',(note,*key))
    return True


def process(db, path, now, auth=None):
    """Claim at most one job, recheck scope and subscription before delivery."""
    day = now.date().isoformat()
    stamp = int(time.time())
    sql = SQL + ' WHERE last_day<? AND clock<=? AND lease<=?'
    args = [day, now.strftime('%H:%M'), stamp]
    if auth:
        sql += " AND owner=? AND channel='inbox'"
        args.append(assistant_history.identity(auth))
    row = db.execute(sql+' ORDER BY last_day,clock,token LIMIT 1',args).fetchone()
    if not row:
        return False
    owner, token = row['owner'], row['token']
    attempt = uuid.uuid4().hex
    key = (owner,token,attempt)
    if not db.execute("""UPDATE focus_watch SET attempt=?,lease=?,state='检查中'
        WHERE owner=? AND token=? AND clock=? AND minimum=? AND channel=? AND binding=?
        AND auto_archive=? AND lease<=? AND last_day<?""", (attempt,stamp+LEASE,owner,token,row['clock'],row['minimum'],
                                         row['channel'],row['binding'],row['auto_archive'],stamp,day)).rowcount:
        db.rollback()
        return False
    db.commit()

    def valid():
        return (db.execute('SELECT 1 FROM focus_watch WHERE owner=? AND token=? AND attempt=?',key).fetchone()
                and ((auth is not None and not row['auto_archive']) or current(db, owner) is not None))

    try:
        actor = auth or current(db, owner)
        if not actor:
            _finish(db,key,now,'暂停','账号或权限已变更，请重新配置')
            return True
        requested = row['auto_archive'] and row['channel'] in ('inbox','preview')
        archive = bool(requested and not production() and focus_archive.allowed(db, actor))
        payload = dict(brief='restore',ref=token)
        if archive:
            payload['archive'] = True
        report = agent_brief.respond(actor,payload,path,'')
        count = report['card']['metrics'][0][1]
        missing = report['card'].get('coverage',{}).get('days')==0
        prepared = None
        if archive and not missing and count >= row['minimum']:
            try:
                prepared = focus_archive.prepare(report,day)
            except (OSError, ValueError) as exc:
                LOG.warning('定时报告生成失败 (%s)',type(exc).__name__)
        db.execute('BEGIN IMMEDIATE')
        if not valid():
            _finish(db,key,now,'暂停','权限或订阅已变更')
        elif missing:
            _finish(db,key,now,'等待数据','查询日期尚无采集覆盖，未发送。稍后自动复查。',unread=True,retry=True,delay=900)
        elif count < row['minimum']:
            _finish(db,key,now,'未达阈值',f"{count} 单，未达到 {row['minimum']} 单")
        elif requested and not _archive(db,key,now,actor,row,prepared):
            return True
        elif row['channel'] == 'inbox':
            _finish(db,key,now,'站内已提醒',f'{count} 单',unread=True)
        elif row['channel'] == 'preview' and _can_preview(actor[0]):
            _finish(db,key,now,'本机演练成功','未外发，仅本人可预览',_receive(card_for(report)),True)
        elif row['channel'] == 'feishu':
            db.commit()
            target = _target(db,actor[0])
            if target['binding_id'] != row['binding']:
                _finish(db,key,now,'暂停','飞书绑定已变更，请重新订阅',unread=True)
                return True
            # Same report/day even if a worker crashes after handing off or user edits the time.
            eid = str(uuid.uuid5(uuid.NAMESPACE_URL,'hexu:focus:'+owner+':'+token+':'+day))
            card = card_for(report)
            db.execute('BEGIN IMMEDIATE')
            if not valid():
                _finish(db,key,now,'暂停','权限或订阅已变更')
                return True
            prior = db.execute('SELECT * FROM employee_sends WHERE request_id=?',(eid,)).fetchone()
            if prior:
                if prior['user_id'] != actor[0]['id'] or prior['binding_id'] != target['binding_id']:
                    _finish(db,key,now,'暂停','今日已有投递记录，绑定已改变，明日再检查')
                    return True
                reply = delivery._status(prior)
                reply['message'] = '今日已有记录，不重复发送。'+reply['message']
            else:
                reply = delivery._outbound(db,actor[0],target,eid,card,guard=valid)
            state = {'accepted':'飞书已受理','sending':'飞书发送中','unknown':'回执待核对','failed':'飞书未发出'}
            _finish(db,key,now,state[reply['status']],reply['message'],unread=True)
        else:
            _finish(db,key,now,'暂停','当前环境不支持这种接收方式')
    except Exception as exc:
        db.rollback()
        # A potentially handed-off delivery must not be retried under a new ID.
        transient = isinstance(exc,sqlite3.OperationalError) or (
            isinstance(exc,server.ResponseError) and getattr(exc,'status',0)==429)
        _finish(db,key,now,'等待重试' if transient else '执行失败',
                '稍后自动重试' if transient else '请检查报表、权限和推送配置，明日再检查',
                unread=not transient,retry=transient)
        LOG.warning('定时报告处理失败 (%s)', type(exc).__name__)
    return True


def run_due(path, limit=32, stop=None):
    processed = 0
    with closing(server.connect()) as db:
        for _ in range(limit):
            if stop and stop.is_set():
                break
            if not processed or time.monotonic() >= beat+PERIOD:
                db.execute('INSERT OR REPLACE INTO focus_worker VALUES(1,?)',(int(time.time()),))
                db.commit()
                beat=time.monotonic()
            if not process(db,path,datetime.now(trade.TZ)):
                break
            processed += 1
    return processed


def loop(path, stop):
    while not stop.is_set():
        try:
            if production():
                full_runtime.refresh()
            run_due(path,stop=stop)
        except Exception as exc:
            LOG.warning('定时报告检查失败 (%s)',type(exc).__name__)
        stop.wait(PERIOD)


@contextmanager
def background(path):
    stop = threading.Event()
    thread = threading.Thread(name='erp-reports',target=loop,args=(path,stop),daemon=True)
    thread.start()
    try:
        yield
    finally:
        stop.set()
        thread.join()


def main():
    parser = argparse.ArgumentParser(description='本机持久助手账套后台检查，默认每 30 秒一次')
    parser.add_argument('--once',action='store_true',help='仅检查一轮')
    args = parser.parse_args()
    from qa import local_jky_erp, sales_period
    from unittest.mock import patch
    # Reuse the data paths only. Never start a site or modify users/session state.
    with patch.object(local_jky_erp,'ORDER_FILE','orders-partial.sqlite3'):
        path = local_jky_erp.private_orders()
    folder = path.parent / 'orders-partial-assistant-acceptance'
    ledger = folder / 'local.sqlite3'
    if not ledger.is_file() or folder.is_symlink() or ledger.is_symlink():
        parser.error('请先启动本机完整助手验收账套')
    for item in (folder,ledger):
        st = item.stat()
        if st.st_uid != os.geteuid() or st.st_mode & 0o077:
            parser.error('账套权限不符合要求')
    with closing(sqlite3.connect(ledger.as_uri()+'?mode=ro',uri=True)) as db:
        if not db.execute("SELECT 1 FROM erp_settings WHERE key='local_jky_ledger' AND value='acceptance-v1'").fetchone():
            parser.error('不是本机验收账套')
    env = dict(ERP_DB=str(ledger),ERP_LOCAL_CONTEXT='acceptance',ERP_LOCAL_CALENDAR='1',
               ERP_COMPACT_ONLY='1',ERP_DEMO='0',ERP_SECURE_COOKIE='0',ERP_JKY_ORDERS_FILE=str(path))
    os.umask(0o077)
    with patch.dict(os.environ,env,clear=True),sales_period.scope():
        from qa import focus
        with closing(server.connect()) as db,db:
            assistant_history.initialize(db)
            focus.init(db)
        if args.once:
            print('本机检查完成，处理',run_due(path),'项')
        else:
            loop(path,threading.Event())


if __name__=='__main__':
    main()
