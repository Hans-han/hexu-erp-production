"""Resolve storefront platforms within one read run. A shop is never a customer."""
import re
import subprocess

METHOD = 'erp.sales.get'
PAGE = 50
CODE = re.compile(r'[\w.-]{1,100}', re.ASCII)


def key(value):
    if type(value) not in (str, int):
        return ''
    s = str(value)
    return s if CODE.fullmatch(s) and s.strip('0.-_') else ''


def validate(params):
    values = params.get('channelCodes')
    codes = values.split(',') if isinstance(values,str) else []
    return (set(params)=={'pageIndex','pageSize','channelCodes'} and params['pageIndex']==0
            and 0<len(codes)<params['pageSize']<=PAGE and len(codes)==len(set(codes))
            and all(key(c) for c in codes))


def matching(reply, requested):
    if not isinstance(reply,dict) or str(reply.get('code'))!='200':
        return {}
    if (reply.get('subCode') not in (None,'',0,'0') and
            (reply.get('subCode')!='0030010042' or reply.get('msg')!='查询成功')):
        return {}
    result = reply.get('result')
    if (not isinstance(result,dict) or result.get('noPrivilegeItem') or result.get('desensitizationItem')
            or not isinstance(result.get('data'),dict)):
        return {}
    info = result['data'].get('salesChannelInfo')
    if isinstance(info,dict):
        info = [info]
    if not isinstance(info,list) or len(info)>len(requested):
        return {}
    out={}
    for r in info:
        if not isinstance(r,dict):
            return {}
        code = key(r.get('channelCode'))
        if code not in requested or code in out:
            return {}
        name = r.get('onlinePlatTypeName')
        out[code] = None
        if (isinstance(name,str) and name.isprintable() and name.strip() not in ('','-','--')
                and len(name)<=120 and str(r.get('isBlockup',0))=='0' and str(r.get('isDelete',0))=='0'):
            out[code] = key(r.get('channelId')),key(r.get('onlinePlatTypeCode')),name.strip()
    return out


class Lookup:
    def __init__(self, fetch, *, limit=2):
        self.fetch = fetch
        self.remaining = limit
        self.cache = {}

    def prepare(self, orders):
        codes = sorted({key(t.get('shopCode')) for t in orders if isinstance(t,dict)
                        and key(t.get('shopId')) and str(t.get('isDelete')).lower() in ('0','false','否')}
                       - {''} - self.cache.keys())
        while codes and self.remaining:
            self.remaining -= 1
            batch,codes = codes[:PAGE-1],codes[PAGE-1:]
            self.cache.update(dict.fromkeys(batch))
            try:
                result = self.fetch(dict(channelCodes=','.join(batch),pageIndex=0,pageSize=PAGE))
                self.cache.update(matching(result,batch))
            except (OSError,ValueError,KeyError,TypeError,RecursionError,subprocess.SubprocessError):
                # A partial channel feed must never invalidate or reclassify a sale.
                pass

    def apply(self, row, order):
        match = self.cache.get(key(order.get('shopCode')))
        if not match or row.get('source_platform'):
            return
        shop, platform, label = match
        if (shop and shop==key(order.get('shopId')) and platform and platform==row.get('platform_code')
                and order.get('shopTypeCode') in (None,'',platform)):
            row['source_platform'] = label

