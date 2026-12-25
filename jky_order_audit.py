"""Workstation-only verification of up to five Jackyun orders. No write method or ERP web route.

An ERP order sample supplies the immutable key set. Optional purchase links must come
from independently verified sales-line → purchase-line allocations, never inferred by SKU.
All prices are decimal strings in yuan. Missing evidence stays null.
"""
import argparse
from collections import defaultdict
from datetime import datetime
from decimal import Decimal
import json
import os
from pathlib import Path
import re

import jackyun_api as api
from jackyun_sync import read_page, source_key
from jky_local_catalog import ROOT, store
from order_snapshot import _optional, requested_fields

OUT = 'erp.storage.goodsdocout.v2'
VENDOR = 'erp.goodssource.getbycol'
PURCHASE = 'erp.purch.get'
LIST = 'erp-goods.pricelist.get'
TYPES = 'erp.pricetype.get'
PRICE_KEYS = ['minPrice'] + ['price'+str(n) for n in range(1,52)]
PRICE_FIELDS = 'skuId,skuBarcode,goodsNo,unitName,currencyCode,isCurrentActive,' + ','.join(PRICE_KEYS)
ORDER_AMOUNTS = {'totalFee':'商品金额','receivedTotal':'已收金额','checkTotal':'对账金额','customerTotalFee':'终端货款',
                 'taxFee':'税额','discountFee':'优惠金额','customerDiscountFee':'终端优惠',
                 'postFee':'预估邮资','receivedPostFee':'应收邮资','customerPostFee':'终端应收邮资'}
LINE_AMOUNTS = {'discountTotal':'抵扣金额','customerPrice':'终端单价','customerTotal':'终端金额','divideSellTotal':'实付金额',
                'shareFavourableAfterFee':'分摊后金额','shareFavourableFee':'分摊金额','discountFee':'优惠',
                'shareOrderDiscountFee':'分摊后优惠','goodsPlatDiscountFee':'货品平台优惠',
                'shareOrderPlatDiscountFee':'分摊后平台补贴','taxFee':'税额'}
OUT_PRICES = {'cuPrice':'出库成本单价','cuValue':'出库成本金额','estPrice':'本位币含税单价',
              'estCost':'本位币含税金额','estPriceNoTax':'本位币单价（estPriceNoTax）','estCostNoTax':'本位币无税金额'}
OUT_CURRENCY = {'transHasTaxPrice':'含税单价','transNoTaxPrice':'无税单价','transHasTaxAmount':'含税金额',
                'transNoTaxAmount':'无税金额','transTaxAmount':'税额'}
HEAD = 'tradeNo tradeId onlineTradeNo tradeStatus tradeTime isDelete chargeCurrencyCode localCurrencyCode warehouseCode warehouseName stockoutNo'.split() + list(ORDER_AMOUNTS)
LINE = ('subTradeId sourceTradeNo sourceSubtradeNo goodsNo goodsName brandName specId specName barcode '
        'unit tradeGoodsUnit sellCount actualSendCount sellPrice sellTotal cost isGift isPlatGift isFit assessmentCostLocal').split() + list(LINE_AMOUNTS)
DOC = 'billNo goodsdocNo warehouseCode redStatus inouttype financeBillStatus currencyCode warehouseName'.split()
MOVEMENT = 'sourceDetailId skuId skuBarcode goodsNo unitName quantity batchNo'.split() + list(OUT_PRICES) + list(OUT_CURRENCY)
VENDOR_COLS = 'skuId,skuBarcode,unitName,vendorNo,goodsSourceId,price,noTaxPrice,sourceType,taxRate,isDefault'
STATUS = {'9090':'已完成', '6000':'发货在途', '1010':'待审核', '5010':'已取消',
          '5020':'已合并', '5030':'已拆分', '4130':'部分发货'}
CODE = re.compile(r'[A-Za-z0-9._+-]{1,120}')


def _value(x):
    if type(x) not in (str, int, Decimal) or not re.fullmatch(r'\d{1,12}(?:\.\d{1,12})?', str(x)):
        return None
    return format(Decimal(x), 'f')


def _yuan(cents):
    return format(Decimal(cents)/100, '.2f') if type(cents) is int and cents >= 0 else None


def _one_code(s):
    s = _optional(s)
    return '' if re.search(r'[,，;；、|\s]', s) or s in ('0','-','--') else s


def _sample(sample):
    items = sample['rows']
    if not 1 <= len(items) <= 15:
        raise ValueError('抽查限 1 至 15 条商品行')
    by_id = {r['line_id']: r for r in items}
    numbers = list(dict.fromkeys(r['order_no'] for r in items))
    if (len(numbers) > 5 or len(by_id) != len(items)
            or any(not CODE.fullmatch(n) for n in numbers)
            or any(not re.fullmatch(r'JKY-[0-9a-f]{64}', k) for k in by_id)):
        raise ValueError('请提供不超过 5 笔销售单的唯一明细')
    return numbers, by_id


def orders_request(numbers):
    if not (1 <= len(numbers) <= 5 and len(set(numbers)) == len(numbers)
            and all(CODE.fullmatch(n) for n in numbers)):
        raise ValueError('订单编号无效')
    cols = HEAD + ['goodsDetail.'+k for k in LINE] + ['scrollId']
    return dict(pageIndex=0, pageSize=6, tradeNo=','.join(numbers), scrollId='', fields=','.join(dict.fromkeys([*cols,*requested_fields()])))


def doc_request(order):
    n = _optional(order['tradeNo'])
    if not CODE.fullmatch(n):
        raise ValueError('未指定关联订单')
    cols = DOC + ['goodsDocDetailList.'+k for k in MOVEMENT]
    params=dict(billNo=n, inouttype="201", pageSize=20, pageIndex=0, selelctFields=','.join(cols))
    out=_one_code(order.get('stockoutNo'))
    if CODE.fullmatch(out):
        params['goodsDocNo']=out
    return params


def _list(value, limit):
    if type(value) is not list or len(value) >= limit or any(type(r) is not dict for r in value):
        raise ValueError('缺页、结果过多或格式异常')
    return value


def _same(item, other):
    fields = [('specId','skuId'), ('barcode','skuBarcode'), ('unit','unitName')]
    return all(_optional(item.get(k)) and _optional(item[k]) == _optional(other.get(v))
               for k,v in fields)


def _exact_line(order, line, rows):
    return [r for r in rows if _same(line, r) and _optional(r.get('goodsNo')) == _optional(line.get('goodsNo'))
            and _optional(order.get('warehouseCode')) and
            _optional(r.get('warehouseCode')) == _optional(order['warehouseCode'])]


def _movement(order, line, docs):
    # One identified issue, one costed blue movement and full quantity.
    if len(docs) != 1 or not _one_code(order.get('stockoutNo')):
        return None
    doc = docs[0]
    if (_optional(doc.get('billNo')) != _optional(order['tradeNo'])
            or _optional(doc.get('goodsdocNo')) != _optional(order.get('stockoutNo'))
            or (order.get('warehouseCode') and _optional(order['warehouseCode']) != _optional(doc.get('warehouseCode')))
            or str(doc.get('inouttype'))!='201' or str(doc.get('redStatus'))!='1'):
        return None
    matches = [r for r in _list(doc.get('goodsDocDetailList'), 501)
               if _optional(r.get('sourceDetailId')) == _optional(line['subTradeId'])]
    if len(matches)!=1 or not _same(line,matches[0]):
        return None
    r=matches[0]
    if _optional(r.get('goodsNo')) != _optional(line.get('goodsNo')):
        return None
    return r


def _cost(order, line, docs):
    r=_movement(order,line,docs)
    if not r or str(docs[0].get('financeBillStatus')) not in {str(i) for i in range(21,30)}:
        return None
    qty, unit, total = map(_value, (r.get('quantity'), r.get('cuPrice'), r.get('cuValue')))
    if (None in (qty,unit,total) or Decimal(unit)<=0 or Decimal(qty) != Decimal(line['sellCount']) or
            abs(Decimal(qty)*Decimal(unit)-Decimal(total)) >= Decimal('0.005')):
        return None
    return unit


def _supply(item, allocation, purchases):
    if not allocation:
        return None
    candidates = [r for r in purchases if
                  _optional(r.get('orderNum')) == allocation['orderNum'] and
                  _optional(r.get('id')) == allocation['id']]
    if len(candidates)!=1:
        return None
    r=candidates[0]
    if (not _same(item, r) or not _optional(item.get('goodsNo')) or
            _optional(r.get('goodsNo')) != _optional(item['goodsNo']) or r.get('currencyCode')!='CNY' or
            _optional(r.get('vendCode')) != allocation['vendCode'] or
            str(r.get('isGift'))!='0' or str(r.get('revwStatus')) not in ('2','20') or
            _value(r.get('quantity')) is None or Decimal(r['quantity']) < Decimal(item['sellCount'])):
        return None
    price=_value(r.get('taxPrice'))
    return price if price is not None and Decimal(price)>0 else None


def _base(row):
    return dict(order_no=row['order_no'], web_order_no=_one_code(row.get('web_order_no')),
                goods_name=row['goods_name'], sku=row['sku'], spec=row.get('spec',''),
                barcode=row.get('barcode',''), qty=str(row['qty']), status=STATUS.get(str(row['status']),'待核'),
                unit='',web_source='', sub_no='', supply=None, cost=None, stock_cost=None, supply_ref=None,
                cost_raw=None, sale=_yuan(row.get('source_sale_unit_cents')), total=_yuan(row.get('sale_cents')),
                notes=[])


def snapshot(sample):
    _sample(sample)
    rows = [_base(r) for r in sample['rows']]
    for row in rows:
        if row['web_order_no']:
            row['web_source']='ERP 快照'
        row['notes']=['仅保存了 ERP 快照，尚未核实原单和关联单据。']
    return dict(source='snapshot',time=sample['time'],rows=rows,issues=[])


def _index(sample, trades):
    numbers, expected = _sample(sample)
    index, seen = {}, set()
    for order in _list(trades,6):
        key = _optional(order.get('tradeNo'))
        if key not in numbers or key in seen or str(order.get('isDelete')).lower() not in ('0','false','否'):
            raise ValueError('原单不在抽查范围、已删除或重复')
        seen.add(key)
        items = _list(order.get('goodsDetail'),16)
        header = _one_code(order.get('onlineTradeNo'))
        if not all(item.get('sourceTradeNo') in (None,'') or
                   _optional(item.get('sourceTradeNo')) == header for item in items):
            header=''
        for line in items:
            order_id, sub = _optional(order.get('tradeId')), _optional(line.get('subTradeId'))
            uid=source_key(api.SALES,order_id,sub)
            if not order_id or not sub or uid in index or uid not in expected or expected[uid]['order_no'] != key:
                raise ValueError('原单明细与抽样身份不一致，未合并')
            if _optional(line.get('goodsNo')) != expected[uid]['sku']:
                raise ValueError('抽样后商品发生变化，未合并')
            index[uid]=(order,line,header if line.get('sourceTradeNo') in (None,'') else '')
    if set(index)!=set(expected):
        raise ValueError('吉客云未返回抽查的全部明细')
    return index


def _price_groups(order,item,row,evidence,offers):
    """Preserve price provenance, including nonbinding quotes and true zeroes."""
    groups=[]
    def signed(v):
        if isinstance(v,(int,Decimal,str)) and str(v).startswith('-'):
            magnitude=_value(str(v)[1:])
            return '-'+magnitude if magnitude is not None else None
        return _value(v)
    def entry(label,v,note=''):
        return dict(label=label,value=signed(v),note=note)
    def fields(source,names):
        return [entry(label,source.get(k)) for k,label in names.items()]
    def add(title,items):
        if items:
            groups.append(dict(title=title,items=items))
    domestic=order.get('localCurrencyCode')=='CNY'
    if order.get('chargeCurrencyCode')=='CNY':
        add('销售单 · 商品行',fields(item,LINE_AMOUNTS))
        add('整单金额 · 同一订单只计一次',fields(order,ORDER_AMOUNTS))
    docs=evidence.get('docs',{}).get(row['order_no'],[])
    movement=_movement(order,item,docs)
    if domestic:
        add('原单成本 · 仅供核查',[entry('货品成本',row['cost_raw'],'原单字段，不能代替出库单价'),
                                  entry('考核成本',item.get('assessmentCostLocal'))])
    if movement:
        doc=docs[0]
        status=str(doc.get('financeBillStatus'))
        row['finance_status']=status
        label='已核对' if row['cost'] else ('尚未核算' if status.isdigit() and int(status)<21 else '需复核')
        out=fields(movement,OUT_PRICES) if domestic else []
        if doc.get('currencyCode')=='CNY':
            out+=fields(movement,OUT_CURRENCY)
        add('销售出库 · '+label,out)
    if domestic:
        entries=[]
        for r in evidence.get('stock',[]):
            if not _same(item,r) or _optional(r.get('goodsNo'))!=row['sku']:
                continue
            code=_optional(r.get('warehouseCode'))
            name=_optional(r.get('warehouseName')) or code or '仓库未标明'
            selected=bool(code and code==row['warehouse_code'])
            counts=[]
            for key,label in [('currentQuantity','现存'),('useQuantity','可用'),('lockedQuantity','锁定'),('purchasingQuantity','采购在途')]:
                amount=signed(r.get(key))
                if amount is not None:
                    counts.append(label+' '+amount)
            entries.append(entry(name+(' · 发货仓' if selected else ''),r.get('costPrice'),' / '.join(counts)))
        add('分仓库存 · 当前成本价',entries)
        for n,r in enumerate(offers,1):
            kind={'0':'普通','1':'代销'}.get(str(r.get('sourceType')),'')
            mark='默认供应商' if str(r.get('isDefault')) in ('1','true','True') else '供应商'
            add('当前报价 '+str(n)+' · '+mark+(' · '+kind if kind else ''),fields(r,{'price':'含税报价','noTaxPrice':'无税报价'}))
    names=defaultdict(set)
    for definition in evidence.get('definitions',[]):
        key=definition.get('priceFieldName')
        label=_optional(definition.get('priceTypeName'))
        if key in PRICE_KEYS and label:
            names[key].add(label)
    for n,r in enumerate((p for p in evidence.get('price',[]) if _same(item,p)
                        and _optional(p.get('goodsNo'))==row['sku'] and p.get('currencyCode')=='CNY'
                        and str(p.get('isCurrentActive'))=='1'),1):
        entries=[]
        for k in PRICE_KEYS:
            if k!='minPrice' and k not in names and r.get(k) is None:
                continue
            label=next(iter(names[k])) if len(names[k])==1 else ('最低售价' if k=='minPrice' else k)
            if row['price_matches']==1 and label in ('零售价','品牌价') and sum(label in v for v in names.values())==1:
                row['retail_price' if label=='零售价' else 'brand_price']=_value(r.get(k))
            entries.append(entry(label,r.get(k),k if k!=label else '价格名称待核'))
        add('生效货品价目'+(' '+str(n) if row['price_matches']>1 else ''),entries)
    return groups


def verify(sample, evidence, allocations=None):
    _, expected = _sample(sample)
    _allocate(allocations if allocations is not None else {}, expected)
    index=_index(sample,evidence['trades'])
    rows=[]
    for prior in sample['rows']:
        uid=prior['line_id']
        order,item,header=index[uid]
        row=_base(prior)
        notes=row['notes']
        own=_one_code(item.get('sourceTradeNo'))
        no=own or header
        status=str(order.get('tradeStatus'))
        qty=_value(item.get('sellCount'))
        row.update(stockout_no=_one_code(order.get('stockoutNo')), spec_id=_optional(item.get('specId')),
                   ordered_at=_optional(order.get('tradeTime')), line_key=uid,
                   web_order_no=no, web_source='商品行' if own else '单头 · 明细无冲突' if header else '',
                   sub_no=_one_code(item.get('sourceSubtradeNo')),goods_name=_optional(item.get('goodsName')) or prior['goods_name'],
                   spec=_optional(item.get('specName')),barcode=_optional(item.get('barcode')),qty=qty,
                   unit=_optional(item.get('unit')),status=STATUS.get(status,'状态待核'),
                   sale=None,total=None)
        if not no:
            notes.append('网店主单号缺失或存在多个来源。')
        if prior.get('web_order_no') and prior['web_order_no']!=no:
            notes.append('网店订单号与抽样时不一致。')
        if order.get('chargeCurrencyCode')=='CNY':
            row.update(sale=_value(item.get('sellPrice')),total=_value(item.get('sellTotal')),paid=_value(item.get('divideSellTotal')))
        else:
            notes.append('结算币种未确认为人民币。')
        domestic = order.get('localCurrencyCode')=='CNY'
        if domestic:
            row['cost_raw']=_value(item.get('cost'))
        if row['sale'] is None:
            notes.append('缺少能确认的人民币销售单价，保留原单金额。')
        elif (not qty or not row['total'] or
              abs(Decimal(row['sale'])*Decimal(qty)-Decimal(row['total']))>=Decimal('0.005')):
            notes.append('单价乘数量与商品销售金额未核平。')
        if row['total'] is not None and prior.get('sale_cents') is not None and Decimal(row['total'])!=Decimal(_yuan(prior['sale_cents'])):
            notes.append('商品销售金额与抽样时不一致。')
        if qty is None or Decimal(qty)!=Decimal(prior['qty']) or Decimal(qty)<=0:
            notes.append('数量缺失或发生变化。')
        if (not row['unit'] or not row['barcode'] or not _optional(item.get('specId')) or
                _optional(item.get('tradeGoodsUnit')) not in ('',row['unit'])):
            notes.append('条码、规格 ID 或交易单位需要复核。')
        if any(str(item.get(k)) in ('1','true','True') for k in ('isGift','isPlatGift','isFit')):
            notes.append('赠品或组合装需要核实计价单位。')
        if status not in ('6000','9090') or (_value(item.get('actualSendCount')) and
                                        Decimal(item['actualSendCount'])!=Decimal(qty or '0')):
            notes.append('订单尚未正常发完或实际发货数不符。')
        if not notes:
            if domestic:
                row['cost']=_cost(order,item,evidence.get('docs',{}).get(row['order_no'],[]))
            row['supply']=_supply(item,(allocations or {}).get(uid),evidence.get('purchases',[]))
        row['amount_checked']=bool(row['sale'] and qty and row['total'] and
                                   Decimal(row['sale'])*Decimal(qty)==Decimal(row['total']))
        row['stock_matches']=sum(_same(item,r) and _optional(r.get('goodsNo'))==row['sku']
                                 for r in evidence.get('stock',[]))
        row['price_matches']=sum(_same(item,r) and _optional(r.get('goodsNo'))==row['sku']
                                 and str(r.get('isCurrentActive'))=='1' and r.get('currencyCode')=='CNY'
                                 for r in evidence.get('price',[]))
        inventory=_exact_line(order,item,evidence.get('stock',[]))
        if len(inventory)==1 and domestic:
            row['stock_cost']=_value(inventory[0].get('costPrice'))
        offers=[r for r in evidence.get('offers',[]) if _same(item,r) and _optional(r.get('vendorNo'))]
        if len(offers)==1 and domestic:
            row['supply_ref']=_value(offers[0].get('price'))
        row.update(warehouse_code=_optional(order.get('warehouseCode')),warehouse_name=_optional(order.get('warehouseName')))
        if row['barcode'] in evidence.get('checked_barcodes',[]):
            row['offer_count']=len(offers)
            if not offers:
                notes.append('供应商价目查询成功，未找到该规格的匹配报价。')
        row['source_brand']=_optional(item.get('brandName')) or prior.get('source_brand','')
        row['supplier_candidates']=sorted({_optional(r.get('vendorNo')) for r in offers})
        allocation=(allocations or {}).get(uid)
        if allocation and row['supply'] is not None and allocation.get('evidence_ref'):
            row['supplier_code']=allocation['vendCode']
            row['purchase_link']=dict(order_no=allocation['orderNum'],line_ref=allocation['id'],
                supplier_code=allocation['vendCode'],unit_price=row['supply'],unit=row['unit'],
                basis='CNY_tax_inclusive',evidence_ref=allocation['evidence_ref'])
        else:
            row['supplier_code']=''
        row['price_groups']=_price_groups(order,item,row,evidence,offers)
        if row['cost'] is None:
            if row.get('finance_status','').isdigit() and int(row['finance_status'])<21:
                notes.append('已匹配出库明细，吉客云尚未完成成本核算。')
            else:
                notes.append('尚未匹配到唯一且已核算的销售出库明细。')
        if row['supply'] is None:
            notes.append('缺少经核实的对应采购明细，不能以当前报价代替。')
        rows.append(row)
    return dict(source='direct', time=evidence['time'], sample_time=sample['time'],
                rows=rows, issues=evidence.get('issues',[]))


def _data(page,method=None):
    if (not isinstance(page,dict) or str(page.get('code'))!='200' or
            (page.get('subCode') not in (None,'',0,'0') and not (
                (page.get('subCode') in ('0030000004','0030010042') and
                 page.get('msg') in ('成功','操作成功','查询成功','success','SUCCESS')) or
                (method==OUT and page.get('subCode')=='0033100001' and page.get('msg')=='查询成功！'))) or
            not isinstance(page.get('result'),dict)):
        raise ValueError('接口未明确成功，请核对权限和订阅')
    def checked(v):
        if isinstance(v,dict):
            if v.get('noPrivilegeItem') or v.get('desensitizationItem'):
                raise ValueError('当前权限不足或返回值已脱敏')
            for item in v.values():
                checked(item)
        if isinstance(v,list):
            for item in v:
                checked(item)
    checked(page)
    return page['result']['data']


def _allocate(mapping, expected):
    if not isinstance(mapping,dict) or set(mapping) - expected.keys():
        raise ValueError('采购关联需要对应抽查明细')
    used=set()
    for a in mapping.values():
        fields={'orderNum','id','vendCode'}
        if (not isinstance(a,dict) or set(a) not in (fields,fields|{'evidence_ref'}) or
                not all(type(a[k]) is str and CODE.fullmatch(a[k]) for k in fields) or
                ('evidence_ref' in a and (not isinstance(a['evidence_ref'],str) or not 1<=len(a['evidence_ref'])<=120
                 or not a['evidence_ref'].isprintable() or a['evidence_ref']!=a['evidence_ref'].strip())) or
                (a['orderNum'],a['id']) in used):
            raise ValueError('采购单、明细及供应商必须唯一且已核对')
        used.add((a['orderNum'],a['id']))


def collect(sample, fetch, allocations=None):
    """Fetch one sales page, at most five issues, one stock page and one offer per barcode."""
    numbers, expected=_sample(sample)
    if allocations is None:
        allocations={}
    _allocate(allocations,expected)
    sales=_data(fetch(api.SALES,orders_request(numbers)))
    trades=sales['trades']
    index=_index(sample,trades)
    issues=[]
    unavailable=set()
    checked_barcodes=set()
    def read(method, params, key, label):
        if method in unavailable:
            return []
        try:
            reply=fetch(method,params)
            if isinstance(reply,dict) and reply.get('subCode')=='0130020310':
                unavailable.add(method)
                issues.append({'供应商价目读取不完整。':'供应商价目接口未订阅。',
                               '出库明细读取不完整，核算价待核。':'销售出库接口未订阅。'}.get(label,label))
                return []
            data=_data(reply,method)
            if method==TYPES:
                if isinstance(data,dict) and 'pricetypelist' in data:
                    data=data['pricetypelist']
                return _list([data] if isinstance(data,dict) else data,100)
            if method==VENDOR and isinstance(data,list):
                result=data
            else:
                result=data[key] if key else data
            if method==OUT and isinstance(result,dict):
                result=[result] if result else []
            rows=_list(result,int(params['pageSize']))
            if method==VENDOR:
                checked_barcodes.add(params['skuBarcodeLeft'])
            return rows
        except api.UnitsUnsubscribedError:
            unavailable.add(method)
            issues.append('应用未订阅查询接口 ' + method)
            return []
        except (KeyError,TypeError,ValueError,OSError,RuntimeError):
            if label not in issues:
                issues.append(label)
            return []

    docs={order['tradeNo']:read(OUT,doc_request(order),None,'出库明细读取不完整，核算价待核。')
          for order in trades if _optional(order.get('stockoutNo'))}
    barcodes=sorted({code for _,item,_ in index.values()
                     if CODE.fullmatch(code:=_optional(item.get('barcode')))})
    stock, offers, purchases=[], [], []
    specs=sorted({_optional(item.get('specId')) for _,item,_ in index.values()
                  if re.fullmatch(r'[0-9]{1,32}',_optional(item.get('specId')))})
    definitions=read(TYPES,{'bizData':'{}'},None,'价格类型读取不完整，保留原字段名。') if specs else []
    active_keys={r.get('priceFieldName') for r in definitions if r.get('priceFieldName') in PRICE_KEYS}
    columns=','.join(k for k in PRICE_FIELDS.split(',') if not active_keys or k not in PRICE_KEYS or k in active_keys or k=='minPrice')
    prices=read(LIST,dict(skuIds=','.join(specs),pageSize=20,pageIndex=0,isDeletes='0',
                          isCurrentActive=1,cols=columns),None,'商品价目读取不完整。') if specs else []
    if barcodes:
        stock=read(api.STOCK,dict(pageSize=100,pageIndex=0,skuBarcode=','.join(barcodes)),
                   'goodsStockQuantity','库存成本读取不完整。')
        for barcode in barcodes:
            params=dict(skuBarcodeLeft=barcode,cols=VENDOR_COLS,pageIndex='0',pageSize='20')
            offers.extend(r for r in read(VENDOR,params,'data','供应商价目读取不完整。')
                          if _optional(r.get('skuBarcode'))==barcode)
    if allocations:
        purchase=','.join(sorted({a['orderNum'] for a in allocations.values()}))
        purchases=read(PURCHASE,dict(orderNums=purchase,revwStatus='2,20',pageIndex=0,pageSize=50),
                       'purchOrder','采购单据读取不完整。')
    evidence=dict(trades=trades,docs=docs,offers=offers,stock=stock,price=prices,definitions=definitions,purchases=purchases,checked_barcodes=checked_barcodes,
                  time=datetime.now(api.BEIJING).strftime('%Y-%m-%d %H:%M:%S'),issues=issues)
    return verify(sample,evidence,allocations)


def run():
    parser=argparse.ArgumentParser(description='仅在本机核验已选订单，绝不写入吉客云')
    parser.add_argument('--cli',help='已获授权的官方 jky-cli 完整路径。默认用系统凭据目录')
    parser.add_argument('--allocations',type=Path,help='已独立核对的采购关联表（私有 JSON）；需为待展示的关联提供 evidence_ref')
    args=parser.parse_args()
    os.umask(0o077)
    sample=json.loads((ROOT/'order_sample.json').read_text())
    allocations=json.loads(args.allocations.read_text()) if args.allocations else None
    if args.cli:
        if not Path(args.cli).is_absolute() or not Path(args.cli).is_file():
            parser.error('请指定吉客云官方 CLI 的完整路径')
        def fetch(method,params):
            return read_page(args.cli,params,method)
    else:
        folder=os.environ.get('CREDENTIALS_DIRECTORY','')
        if not Path(folder).is_absolute():
            parser.error('请先配置吉客云本地只读授权，或指定 --cli')
        path=Path(folder)/'app.json'
        if path.is_symlink() or path.stat().st_mode & 0o077:
            parser.error('请使用独立的私有应用凭据文件')
        app=json.loads(path.read_text())
        def fetch(method,params):
            return api._send_read(method, params, app, 25, 4_000_000)
    result=collect(sample,fetch,allocations)
    result['via']='local-cli' if args.cli else 'local-api'
    store(ROOT,'order_audit.json',result)
    print('已核对',len(result['rows']),'条抽样明细。未向吉客云写入任何数据。')


if __name__=='__main__':
    try:
        run()
    except (ValueError,KeyError,OSError,TypeError,RuntimeError):
        raise SystemExit('查询未完成，请检查授权、样本一致性和对应单据。上次结果保留。') from None
