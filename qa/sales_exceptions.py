"""Read-only exception projection; reasons never infer a price from incomplete evidence."""
from decimal import Decimal, InvalidOperation

def quote_state(row, refs, web_orders, web_quotes, api_quotes=None):
    return quote_comparison(row, refs, web_orders, web_quotes, api_quotes)[0]

def quote_comparison(row, refs, web_orders, web_quotes, api_quotes=None):
    """Return the status and the exact customer quote used to compare."""

    from qa import sales_clients
    if row['status'] in ('4121','9000') or row['gift']:
        return None,None
    if row.get('api_code') and api_quotes is not None:
        index, channel, code = api_quotes, row.get('api_channel'), row['api_code']
        if not channel:
            return '未核对',None
    elif web_orders is not None:
        if not row.get('web_order_no') or not row.get('qty'):
            return '未核对',None
        key = (row['order_no'],row['web_order_no'],row['sku'],row['spec'],Decimal(str(row['qty'])))
        candidates = web_orders.get(key, [])
        try:
            matched=len(candidates)==1 and Decimal(candidates[0]['单价'])*100==row.get('source_sale_unit_cents')
        except (InvalidOperation, TypeError):
            matched=False
        if not matched:
            return '未核对',None
        source = candidates[0]
        index, channel, code = web_quotes, source['销售渠道'], source['客户编号']
        if row.get('api_code') and row['api_code']!=code:
            return '未核对',None
    else:
        ref=refs.get(row['line_id'],{})
        suggestions=ref.get('suggestions',[])
        state=ref.get('quoteState','未核对')
        if state not in ('一致','价差'):
            return state,None
        if len(suggestions)!=1:
            return '报价待核',None
        q=suggestions[0]
        unit=(row.get('unit') or '').strip()
        try:
            cents=Decimal(str(q.get('amount')))*100
        except (InvalidOperation, TypeError):
            return '报价待核',None
        if (not unit or (q.get('unit') or '').strip()!=unit or not cents.is_finite()
                or not 0<cents<=100000000 or cents!=int(cents)
                or q.get('reason')!='吉客云客户编号、双单号与商品已核对'):
            return '报价待核',None
        parsed=dict(cents=int(cents),unit=unit,sheet=q.get('number'),source='吉客云网页报价快照')
        if row['source_sale_unit_cents'] is None:
            return '未核对',parsed
        return ('一致' if row['source_sale_unit_cents']==parsed['cents'] else '价差'),parsed
    if not code or not row.get('sku') or not row.get('ordered_at'):
        return '未核对',None
    options=index.get((code,row['sku']),[])
    if not options:
        return ('无对应商品报价' if any(k[0]==code for k in index) else '客户无报价'),None
    offer=sales_clients.offer(options,row,channel,row['ordered_at'])
    if not offer:
        return '报价待核',None
    offer=dict(offer,source='吉客云 API 报价快照' if index is api_quotes else '吉客云网页报价快照')
    if row.get('source_sale_unit_cents') is None:
        return '未核对',offer
    return ('一致' if row['source_sale_unit_cents']==offer['cents'] else '价差'),offer
