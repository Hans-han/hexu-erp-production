"""Offline preview of collector and Web cutoff changes. No network or file writes."""
import argparse
from datetime import datetime, timedelta, timezone
import json
from pathlib import Path

BJ = timezone(timedelta(hours=8))
FMT = '%Y-%m-%d %H:%M:%S'
MODULES = {
    'stock': ('inventory_catalog', '按原增量进度续采，再核对锁定量。'),
    'jackyun': ('sales_reader', '沿用同一应用、输出和时间窗口续采。仅完整窗口发布成功后核对订单。'),
    'supplier': ('jky_financial', '保留各类快照和未完成进度。核对财务定时时刻及四类资料。'),
    'retail': ('retail_reference', '先确认库存有效，再核对定时器覆盖日期。此任务只接受日期。'),
    'settlement': ('jky_settlement', '另核剩余请求预算。42 天完整窗口至少需要 12 次请求。'),
}


def overview(live, now):
    from live_sources import LIMITS, deadline
    sources = {r['channel']:r for r in live}
    result = []
    for channel, (key, title) in LIMITS.items():
        row = sources.get(channel, {})
        module, tip = MODULES[channel]
        plan = deadline(channel, now) or dict(state='missing',label='截止时间未配置')
        if plan['state']=='missing' and not row:
            tip = '先确认是否启用该任务。' + tip
        if channel=='retail' and plan.get('until') and not plan['until'].endswith(' 23:59:59'):
            tip = '网页显示时分秒与任务按日截止口径不一致。' + tip
        if (row.get('state') or '').endswith('读取失败'):
            tip = '检查报表是否存在、是否可读、格式和时间是否有效。' + tip
        success = row.get('last_success_at')
        if channel in ('retail', 'supplier'):
            success = row.get('as_of')
        result.append(dict(channel=channel,name=title,module=module,
                           key='ERP_JKY_'+key+'_UNTIL',deadline=plan,
                           state=row.get('state','未接入快照'),issue=row.get('issue'),
                           last_success_at=success,as_of=row.get('as_of'),
                           attempted_at=row.get('attempted_at'),resume_at=row.get('resume_at'),
                           categories=row.get('categories', []),tip=tip))
    return dict(checked_at=now.strftime(FMT), channels=result)


def _stamp(raw):
    if type(raw) is not str or len(raw)!=19:
        raise ValueError('时间格式不正确')
    parsed=datetime.strptime(raw,FMT)
    if parsed.strftime(FMT)!=raw:
        raise ValueError('时间格式不正确')
    return parsed


def preflight(doc, now, *, compare=False):
    """Validate an exported proposal, including a stale-plan check before handoff."""
    from live_sources import LIMITS, deadline
    if (type(doc) is not dict or set(doc)!={'checked_at','items','version'} or
        type(doc['version']) is not int or doc['version']!=1 or type(doc['items']) is not list
        or not 1 <= len(doc['items']) <= len(MODULES)):
        raise ValueError('续采清单格式有误')
    if _stamp(doc['checked_at'])>now:
        raise ValueError('请核对北京时间')
    result={}
    for item in doc['items']:
        if type(item) is not dict or set(item)!={'channel','previous','task_until','web_until'}:
            raise ValueError('任务字段有误')
        key=item['channel']
        if type(key) is not str or key not in MODULES or key in result:
            raise ValueError('任务未知或重复')
        task,web=item['task_until'],item['web_until']
        if type(task) is not str or task!=web or len(task)!=(10 if key=='retail' else 19):
            raise ValueError('任务与网页截止时间不一致或格式错误')
        end=_stamp(task+' 23:59:59' if key=='retail' else task)
        previous=item['previous']
        if end<=now or (previous is not None and end<=_stamp(previous)):
            raise ValueError('新期限必须晚于当前时间与原计划')
        if compare:
            current=deadline(key,now) or {}
            if current.get('state')=='invalid' or previous!=current.get('until'):
                raise ValueError('当前配置与导出前不符，请先刷新重新预检')
        result[key]=dict(module=MODULES[key][0],task_until=task,
                         web_key='ERP_JKY_'+LIMITS[key][0]+'_UNTIL',web_until=web)
    return result


def _unique(pairs):
    if len(dict(pairs))!=len(pairs):
        raise ValueError('重复字段')
    return dict(pairs)


def main():
    cli=argparse.ArgumentParser(description='只读校验吉客云续采清单，不修改任务或连接平台')
    cli.add_argument('file',type=Path)
    cli.add_argument('--compare',action='store_true',help='额外对照运行环境的原截止时间')
    args=cli.parse_args()
    try:
        with args.file.open('rb') as stream:
            payload=stream.read(8193)
        if len(payload)>8192:
            raise ValueError
        doc=json.loads(payload.decode('utf-8-sig'),object_pairs_hook=_unique)
        checks=preflight(doc,datetime.now(BJ).replace(tzinfo=None),compare=args.compare)
    except (ValueError,OSError,RecursionError,OverflowError):
        cli.error('预检未通过，请核对清单格式、原配置、截止时间和重复任务')
    for values in checks.values():
        print('{module} --until "{task_until}"    {web_key}="{web_until}"'.format(**values))
    print('仅完成参数预检。尚未修改定时器、应用配置或上游授权。')


if __name__=='__main__':
    main()
