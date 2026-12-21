"""Connect localfinance to published, read-only ERP snapshots, never collector secrets."""
import os
from pathlib import Path

FILES = {
    'ERP_AGENT_FILE': ('hexu-agent-reports','daily.json'),
    'ERP_JKY_INVENTORY_FILE': ('hexu-inventory','catalog.json'),
    'ERP_JKY_ORDERS_FILE': ('hexu-inventory','orders.sqlite3'),
    'ERP_JKY_FINANCE_FILE': ('hexu-inventory','finance.json'),
    'ERP_JKY_SETTLEMENT_FILE': ('hexu-inventory','settlement.json'),
    'ERP_JKY_HISTORY_FILE': ('hexu-inventory','history.sqlite3'),
}


def resolve(root, env):
    root = Path(root).expanduser().resolve()
    found = {}
    for name,(sub,filename) in FILES.items():
        explicit = env.get(name,'').strip()
        paths = [Path(explicit).expanduser()] if explicit else [root/filename,root/sub/filename]
        matches = [p for p in paths if p.is_file() and not p.is_symlink()]
        if len(matches)>1:
            raise ValueError(f'{filename} 存在多个版本，请明确指定 {name}')
        if matches:
            found[name]=str(matches[0].absolute())
        elif explicit:
            raise ValueError(f'{name} 指定的报表不可用')
    missing=[]
    if 'ERP_AGENT_FILE' not in found:
        missing.append('千川 daily.json')
    if not {'ERP_JKY_INVENTORY_FILE','ERP_JKY_ORDERS_FILE','ERP_JKY_FINANCE_FILE','ERP_JKY_SETTLEMENT_FILE'} & found.keys():
        missing.append('吉客云 catalog.json、orders.sqlite3、finance.json 或 settlement.json 至少一份')
    if missing:
        raise ValueError(f'报表目录 {root} 缺少'+'、'.join(missing)+'。未加载模拟数据。')
    if env.get('ERP_REBATE_AGENT_ID'):
        found['ERP_REBATE_AGENT_ID']=env['ERP_REBATE_AGENT_ID']
    return found


def verify():
    import live_sources, agent_read, live_compact_ads
    who=dict(name='localfinance',role='admin')
    feed=agent_read.load()
    identity=feed.get('agent_id',feed.get('agent'))
    if not identity or not str(identity).isdigit() or int(identity)<=0:
        raise ValueError('千川日报缺少有效的代理商标识')
    os.environ['ERP_REBATE_AGENT_ID']=str(identity)
    live_compact_ads.read(who,False)
    statuses=live_sources.status(who,False)
    if not any(x['channel']=='qianchuan_spend' for x in statuses):
        raise ValueError('未识别千川日报')
    for s in statuses:
        print(s['name'],s['state'],s.get('as_of') or '日期未知',
              s['count'] if s.get('count') is not None else '数量未知',s['unit'])
    if any(s['state']=='读取失败' for s in statuses):
        raise ValueError('来源格式异常，请检查发布的报表。不会改用演练数据。')
    for name,(_,filename) in FILES.items():
        if name not in os.environ:
            print('未接入',filename)
    return statuses
