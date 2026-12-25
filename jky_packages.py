"""Optional, bounded resolution of a missing bundle name. Never derive sales lines or prices."""
import re
import subprocess

METHOD = 'erp-goods.goods.listgoodspackage'
PAGE = 30


def _key(value):
    if type(value) not in (int, str):
        return ''
    code = str(value).strip()
    return code if re.fullmatch(r'[\w.+/-]{1,120}', code) and code not in ('0','-','--') else ''


def _available(response, code):
    # The live endpoint returns result.data as an array; the CLI also documents an object.
    result = response.get('result')
    if (str(response.get('code')) != '200' or not isinstance(result,dict)
            or result.get('noPrivilegeItem') or result.get('desensitizationItem')
            or (response.get('subCode') not in (None,'',0,'0')
                and (response.get('subCode') != '0253000001' or response.get('msg') != '查询成功'))):
        return []
    products = result.get('data')
    if isinstance(products,dict):
        products = [products]
    if not isinstance(products,list) or len(products)>=PAGE:
        return []
    out=[]
    for product in products:
        if (not isinstance(product,dict) or _key(product.get('goodsNo'))!=code
                or str(product.get('isBlockup'))!='0'):
            continue
        name, parent = product.get('goodsName'), _key(product.get('skuId'))
        if not parent or not isinstance(name,str) or not name.strip() or not name.isprintable() or len(name)>120:
            continue
        children=product.get('goodsPackageDetail')
        if (not isinstance(children,list) or not children or len(children)>1000
                or not all(isinstance(child,dict) and _key(child.get('packageSkuId'))==parent for child in children)):
            continue
        out.append((parent,name.strip(),{(_key(c.get('goodsNo')),_key(c.get('skuId'))) for c in children}))
    return out


class Lookup:
    """Cache by exact parent code for this collection only. Use no personal or cost fields."""
    def __init__(self, fetch, *, limit=2):
        self.fetch = fetch
        self.remaining = limit
        self.cache = {}

    def apply(self, row, item):
        if row.get('combo_name') or not row.get('goods_type','').startswith('组合装'):
            return
        sku, spec = _key(row.get('sku')), _key(item.get('specId'))
        child = row.get('combo_role')=='child'
        # Never search by loose component name. A child can belong to many kits.
        code = _key(row.get('combo_sku')) if child else sku
        if not (code and sku and spec):
            return
        if code not in self.cache:
            if self.remaining<=0:
                return
            self.remaining-=1
            try:
                page=self.fetch(dict(goodsNo=code,pageIndex=0,pageSize=PAGE))
                self.cache[code]=_available(page,code) if isinstance(page,dict) else []
            except (ValueError, OSError, KeyError, TypeError, RecursionError, subprocess.SubprocessError):
                # Keep the original line and its review flag if catalogue access fails.
                self.cache[code]=[]
        matches=[name for parent,name,parts in self.cache[code]
                 if ((sku,spec) in parts if child else parent==spec)]
        if len(matches)==1:
            row.update(combo_sku=code,combo_name=matches[0])
            if not child:
                row.update(combo_role='parent',goods_type='组合装母件')

