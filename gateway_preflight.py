"""Check the compact gateway's explicit write exceptions from nginx -T on stdin.

Never opens a connection or writes configuration. This is a static check of
one specific map, not a substitute for testing authentication and role checks.
"""
import argparse
import re
import sys


ROUTES = {
    'staff': ('/api/staff','/api/staff/credentials','/api/staff/status','/api/staff/modules','/api/staff/ad-scope'),
    'plan': ('/api/trade/stock-plan',),
    'desks': ('/api/sales-desk','/api/collection-desk','/api/ad-monitor'),
    'feishu': ('/api/employee/feishu','/api/employee/feishu/send','/api/report-delivery'),
}


def missing(raw, features):
    clean = re.sub(r'(?m)#.*$', '', raw)
    maps = re.findall(r'\bmap\s+(?:"\$request_method:\$uri"|\$request_method:\$uri)\s+'
                      r'\$hx_block\s*\{([^{}]*)\}', clean)
    if len(maps)!=1 or len(re.findall(r'(?:^|;)\s*default\s+1\s*(?=;)', maps[0])) != 1:
        raise ValueError('未确认唯一且默认拒绝写入的禾序网关规则')
    explicit = set()
    for rule in maps[0].split(';'):
        if not rule.strip() or rule.strip().split()==['default','1']:
            continue
        match = re.fullmatch(r'\s*("?)([A-Z]+:/[a-zA-Z0-9_./-]+)\1\s+([01])\s*',rule)
        if match and match[3]=='0':
            explicit.add(match[2])
        elif not match and not re.match(r'^\s*"?~\^?GET:',rule):
            raise ValueError('包含额外或动态匹配规则，需人工核对写入范围')
    return [path for f in features for path in ROUTES[f] if 'POST:'+path not in explicit]


def main():
    parser=argparse.ArgumentParser(description='只读检查精简版网关的精确写入路径')
    parser.add_argument('features',choices=tuple(ROUTES),nargs='+')
    args=parser.parse_args()
    try:
        blocked=missing(sys.stdin.read(4_194_304),args.features)
    except ValueError as error:
        print(str(error))
        return 2
    for path in blocked:
        print('未明确放行 POST',path)
    if not blocked:
        print('所选路径均已列明。仍需验证登录、岗位和会话。')
    return int(bool(blocked))


if __name__=='__main__':
    sys.exit(main())
