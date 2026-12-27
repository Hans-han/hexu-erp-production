"""One-to-one lookup for local order exports. A row number is never an upstream ID."""
from collections import defaultdict

# 商品行 ID is the ERP's opaque ID derived from the source trade and detail IDs.
# A web sub-order number is a different identifier and can itself be repeated.
DETAILS = {'网店子订单号':'web_sub_order_no', '货品条码':'barcode', '单位':'unit'}
OPTIONAL = ('商品行 ID', *DETAILS)
KEY = ('order_no','web_order_no','sku','goods_name','spec','qty','gift')


def key(row):
    return tuple(row.get(k) for k in KEY)


def details(raw):
    import order_snapshot as snap
    values = {}
    for col, field in DETAILS.items():
        if raw.get(col):
            value = snap._single_number(raw[col]) if field=='web_sub_order_no' else snap._label(raw[col])
            if not value and raw[col] not in ('-', '--', '0'):
                raise ValueError('销售明细标识不完整，请核对子单号、条码与单位')
            if value:
                values[field] = value
    return values


class Index:
    def __init__(self, rows):
        self.by_id = {}
        self.by_key = defaultdict(list)
        for row in rows:
            line = row.get('line_id')
            if not line or line in self.by_id:
                raise ValueError('原单商品行 ID 缺失或重复')
            self.by_id[line] = row
            self.by_key[key(row)].append(row)

    def resolve(self, row, line=''):
        """An explicit but inconsistent ID must not fall back to an approximate match."""
        def compatible(old):
            # Amounts validate an identity, they must not select one of two identical products.
            return row.get('sale_cents')==old.get('sale_cents') and not any(row.get(k) not in ('',None) and old.get(k) not in ('',None) and row[k]!=old[k]
                           for k in (*DETAILS.values(),'source_sale_unit_cents','ordered_at'))
        if not all(row.get(k) for k in ('order_no','web_order_no','sku','goods_name')) or row.get('gift') not in (0,1):
            if line:
                raise ValueError('商品行 ID 需要同时核对双单号、商品和赠品状态')
            return None
        if line:
            old = self.by_id.get(line)
            if old is None or key(old)!=key(row) or not compatible(old):
                raise ValueError('商品行 ID 与双单号或商品明细不符，请重新核对来源')
            return old
        candidates = self.by_key.get(key(row), ())
        # Missing evidence cannot disambiguate a tie. Never pick by position,
        # and never subtract already matched rows to infer another identity.
        if len(candidates)>1:
            dimensions = [k for k in DETAILS.values() if row.get(k)]
            if not dimensions:
                return None
            options = [old for old in candidates
                       if not any(old.get(k) and old[k]!=row[k] for k in dimensions)]
            if len(options)!=1 or any(not options[0].get(k) for k in dimensions):
                return None
            candidates = options
        if len(candidates)==1 and compatible(candidates[0]):
            return candidates[0]
        return None
