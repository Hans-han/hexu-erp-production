"""Read-only assistant export. Rebuild the ranking from the authorized daily feed."""
import base64
from contextlib import closing
from datetime import timedelta
import hashlib
import json
import re

import ad_monitor
import business_desks
import jobs
import qc_spend
import server
import staff_modules


def _valid_query(p):
    return (isinstance(p, dict) and set(p)=={'batch','day','limit','cents','compare','customer','proof'}
            and p['batch']=='ad_excel'
            and isinstance(p['day'],str) and re.fullmatch(r'[0-9]{4}-[0-9]{2}-[0-9]{2}',p['day'])
            and type(p['limit']) is int and 1<=p['limit']<=100
            and (p['cents'] is None or qc_spend.cents(p['cents']))
            and type(p['compare']) is bool and isinstance(p['customer'],str)
            and len(p['customer'])<=180 and p['customer'].isprintable()
            and isinstance(p['proof'],str) and re.fullmatch('[a-f0-9]{64}',p['proof']))


def _sum(values):
    amount=0
    for n in values:
        if not qc_spend.cents(n) or not qc_spend.cents(amount+n):
            return None
        amount+=n
    return amount


def _split(d):
    grant=paid=0
    for prefix,total in (('',d['total_cents']),('standard_',d['standard_cents'])):
        g,p=d.get(prefix+'grant_cents'),d.get(prefix+'non_grant_cents')
        if _sum((g,p))!=total:
            return None,None
        grant+=g
        paid+=p
    return grant,paid


def _groups(db, user, day, now, customer):
    source,details=ad_monitor._day_snapshot(db,user,day,now)
    groups={}
    for row in source.get(day.isoformat(),[]):
        name=row['customer'].strip()
        if row['mismatch'] or not name or (customer and name!=customer):
            continue
        key,aid=row['company_id'],row['advertiser_id']
        group=groups.setdefault(key,dict(name=name,parts=[],valid=True))
        d=details.get(aid) or {}
        total=_sum((d.get('total_cents'),d.get('standard_cents')))
        if (name!=group['name'] or d.get('owner_mismatch') or d.get('standard_split_issue')
                or total is None or d['total_cents']!=row['cost_cents']
                or d.get('promotion_cents') not in (total,None)):
            group['valid']=False
            continue
        fields=('total_cents','standard_cents','grant_cents','non_grant_cents',
                'standard_grant_cents','standard_non_grant_cents','promotion_cents','first_cents','quality_cents')
        part=[aid,row['advertiser_name'].strip() or aid,*(d.get(k) for k in fields)]
        group['parts'].append((part,d))
    out={}
    for key,group in groups.items():
        if not group['valid']:
            continue
        parts,rows=zip(*sorted(group['parts'],key=lambda p:p[0][0]))
        full=_sum(d['total_cents'] for d in rows)
        standard=_sum(d['standard_cents'] for d in rows)
        amount=_sum((full,standard))
        if amount is None:
            continue
        splits=[_split(d) for d in rows]
        def ratio(field):
            if any(not qc_spend.cents(d.get('promotion_cents')) or
                   not qc_spend.cents(d.get(field)) or d[field]>d['promotion_cents'] for d in rows):
                return None
            return qc_spend.share(_sum(d[field] for d in rows),amount)
        # Same order as AssistantAds.jsx. IDs, labels and each account's amounts
        # participate, so equal and opposite changes cannot cancel in the proof.
        out[key]=[key,group['name'],amount,full,standard,ratio('first_cents'),ratio('quality_cents'),
                  _sum(g for g,_ in splits),_sum(p for _,p in splits),list(parts)]
    return out


def _money(cents):
    return '待核' if cents is None else cents/100


def _ratio(bps):
    return '待核' if bps is None else f'{bps/100:.2f}%'


def read(auth,payload):
    user,scope=auth
    if (not user or scope is not None or user['role']!='admin' or user['ad_scoped']
            or server.reserved_staff(user['name']) or server.ai_reader(user)
            or not business_desks.allowed(user,business_desks.MONITOR)):
        raise server.ResponseError(403,'仅开放给有广告权限的非限定管理员')
    if not _valid_query(payload):
        raise server.ResponseError(400,'请重新选择广告报表')
    now=ad_monitor._now()
    day=ad_monitor._date(payload['day'],now)
    today=day==now.date()
    prior=day-timedelta(days=7)
    limit,threshold,customer,compare=(payload[k] for k in ('limit','cents','customer','compare'))
    with closing(server.connect()) as db:
        db.execute('BEGIN')
        if staff_modules.selection(db,user) is not None:
            raise server.ResponseError(403,'当前模块权限不支持导出')
        groups=_groups(db,user,day,now,customer)
        week=_groups(db,user,prior,now,customer) if compare else {}
    eligible=[r for r in groups.values() if threshold is None or r[2]>threshold]
    ranked=sorted(eligible,key=lambda r:(-r[2],r[0]))[:limit]
    proof=[day.isoformat(),today,limit,threshold,customer,compare,len(eligible),
           [[r,week.get(r[0])] for r in ranked]]
    digest=hashlib.sha256(json.dumps(proof,ensure_ascii=False,separators=(',',':')).encode()).hexdigest()
    if not ranked or payload['proof']!=digest:
        raise server.ResponseError(409,'广告快照、归属或排行已变化，请刷新后再下载')
    status='今日快照，非全天' if today else '历史业务日快照，按已采集数据'
    headers=['排名','业务日期（北京时间）','客户','客户 ID','账户数','推广总额（元）','全域推广（元）',
             '标准推广（元）','首发占比','优质占比','赠款（元）','非赠款（元）','快照状态']
    if compare:
        headers+=['上周同期日期','同期推广总额（元）']
    output=[]
    for i,(key,name,total,full,standard,first,quality,grant,paid,parts) in enumerate(ranked,1):
        row=[i,day.isoformat(),name,key,len(parts),_money(total),_money(full),_money(standard),
             _ratio(first),_ratio(quality),_money(grant),_money(paid),status]
        if compare:
            row.extend([prior.isoformat(),_money(week[key][2] if key in week else None)])
        output.append(row)
    output.extend([(),('导出范围',f'符合条件 {len(eligible)} 家，导出前 {len(ranked)} 家'+
                  ('' if threshold is None else f'，推广总额高于 {threshold/100:.2f} 元')),
                  ('来源','千川账户日报，按各业务日实际归属核对。金额单位为元。'),
                  ('口径','推广总额＝标准＋全域。首发、优质各除以推广总额，标签可重叠。'),
                  ('待核','未能对平、缺少分项或占比分母为零时不补零。未核客户不参与排名。')])
    if compare:
        output.append(('上周同期','同一客户按七天前的账户归属统计；同期缺报或未对平显示待核。'))
    name='千川客户消耗排行_'+day.isoformat()+('_含上周同期' if compare else '')+'.xlsx'
    return dict(name=name,content=base64.b64encode(jobs.xlsx(headers,output)).decode('ascii'))
