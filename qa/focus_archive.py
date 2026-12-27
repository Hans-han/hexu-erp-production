"""Archive an opted-in local report from the exact snapshot used for its alert."""
import base64
import os
import uuid

import full_runtime
import server
import staff_modules


def allowed(db, auth):
    user, scope = auth
    if (os.getenv('ERP_LOCAL_CONTEXT') != 'acceptance' or full_runtime.enabled()
            or 'ad_scoped' not in user.keys() or not server.internal_workspace(user)):
        return False
    from qa import jky_assistant
    if not jky_assistant.allowed(db, user):
        return False
    if user['role'] == 'sales':
        return (scope is not None and
                {'materials', 'orders_excel'} <= set(staff_modules.selection(db, user) or []))
    return user['role'] == 'admin' and user['name'] == 'localadmin'


def prepare(report, day):
    # Use the card already calculated for this owner. Do not run a second query
    # against a potentially newer snapshot, or persist user prompts/model text.
    import jobs
    card = report['card']
    if card.get('invoice') or card.get('kind') != 'brief':
        raise ValueError('仅支持订单报表订阅')
    coverage = card.get('coverage', {})
    note = f"截至 {coverage.get('through') or '未提供'}"
    if 'days' in coverage:
        note += f" · 日期覆盖 {coverage['days']}/{coverage['expected']} 天"
    if 'missing' in coverage:
        note += f" · {coverage['missing']} 行缺金额"
    rows = card['rows']
    shown = f"卡片展示 {len(rows)}/{card['total']} 行"
    title = f"定时报告 · {card['title']} · {day}"
    labels = card.get('archive', {})
    notes = [shown, note, labels.get('note')]
    fields = dict(title=title, note='。'.join(v for v in notes if v),
                  **{k: labels[k] for k in ('month', 'brand', 'party') if k in labels})
    raw = jobs.xlsx(card['columns'], [
        *rows, (), ('范围', card['source']), ('覆盖', note), ('显示', shown),
        ('口径', '汇总按全部匹配原单统计，含取消和售后。缺采不计零。'), *card['metrics']])
    return fields, dict(name=title+'.xlsx', content=base64.b64encode(raw).decode('ascii'))


def store(user, owner, token, day, prepared):
    # Match server.local_archive_request's private account identifiers. Never
    # take a target account, batch, destination or file from an HTTP payload.
    from local_archive import save_scheduled
    actor = 'sales:'+str(user['id']) if user['role'] == 'sales' else user['name']
    number = uuid.uuid5(uuid.NAMESPACE_URL, 'hexu:archive:'+owner+':'+token+':'+day)
    batch = '订阅-'+day+'-'+number.hex
    return save_scheduled(server.dbpath().parent/'archive', actor, batch, *prepared)
