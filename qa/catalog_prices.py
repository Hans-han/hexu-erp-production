"""Separate reference prices from customer quotations. No approval or posting."""
from collections import defaultdict,Counter
from decimal import Decimal,InvalidOperation
import json,sqlite3,sys
from pathlib import Path
from contextlib import closing
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from jky_local_catalog import ROOT,store
import order_snapshot as snap

def positive(v):
 try:
  n=Decimal(str(v))
  return n.is_finite() and n>0
 except InvalidOperation:return False

def order_index(orders):
 index=defaultdict(list)
 for h in orders:
  for g in h['items']:
   web=snap._single_number(g.get('sourceTradeNo')) or snap._single_number(h.get('onlineTradeNo'))
   if web and str(h.get('isDelete')) in ('False','0'):
    index[h['tradeNo'],web,str(g.get('specId')),g.get('goodsNo')].append((h,g))
 return index

def join(lines,matched,prices,quotes,types,orders=()):
 sales=order_index(orders)
 index=defaultdict(list)
 for r in prices:
  if str(r.get('isCurrentActive'))=='1' and r.get('currencyCode')=='CNY':
   index[str(r['skuId']),r['goodsNo']].append(r)
 offers=defaultdict(list)
 for h in quotes:
  if h.get('quotationStatusExplain')!='已生效' or not h.get('customerCode') or h.get('mode')!='按规格报价':continue
  for g in h['items']:
   if positive(g.get('quotedPrice')):offers[str(g.get('skuId')),g.get('goodsNo')].append((h,g))
 counts=Counter()
 output={}
 for x in lines:
  k=x['line_id']
  ref=matched[k]
  sid=ref['skuId']
  if not sid:continue
  key=sid,x['sku']
  candidates=[r for r in index[key] if not x['barcode'] or x['barcode']==r.get('skuBarcode')]
  row={}
  if len(candidates)==1:
   counts['价目记录']+=1
   price=candidates[0]
   row['reference']={label:str(price[field]) for field,label in types.items() if positive(price.get(field))}
   row['unit']=price.get('unitName','')
   if row['reference']:
    counts['正数参考价']+=1
    counts.update(row['reference'].keys())
  possible=[(h,g) for h,g in offers[key] if h.get('expirydateBegin') and h['expirydateBegin']<=x['ordered_at']
            and not any(h.get(f) and x['ordered_at']>=h[f] for f in ('invalidTime','expirydateEnd'))]
  if possible:
   counts['有效报价覆盖商品行']+=1
   hits=sales.get((x['order_no'],x['web_order_no'],*key),[])
   if len(hits)!=1:
    counts['原单未唯一关联']+=1
   else:
    sale,item=hits[0]
    if not sale.get('customerCode'):
     counts['原单缺客户编码']+=1
    elif (sale.get('tradeTime')!=x['ordered_at'] or item.get('specName')!=x['spec']
          or str(item.get('sellCount'))!=str(x['qty']) or x['gift'] or str(item.get('isGift')) not in ('0','False')
          or str(sale.get('tradeStatus'))!=str(x['status']) or ref.get('reason')!='已匹配'):
     counts['原单或商品需复查']+=1
    else:
     counts['已核对客户编码']+=1
     for h,g in possible:
      if h['customerCode']!=sale['customerCode']:continue
      if str(h.get('channelId'))=='0' and not h.get('channelName'):pass
      elif not h.get('channelId') or str(h['channelId'])!=str(sale.get('shopId')):continue
      amount=Decimal(str(g['quotedPrice']))
      p=x['source_sale_unit_cents']
      same=None if p is None or not positive(item.get('sellPrice')) or Decimal(str(item['sellPrice']))*100!=p else amount*100==p
      reason='客户编码与规格一致'
      if not g.get('unit') or g['unit']!=item.get('unit'):reason+=' · 单位待核'
      if not h.get('currencyCode') or h['currencyCode']!=sale.get('chargeCurrencyCode'):reason+=' · 币种待核'
      row.setdefault('suggestions',[]).append(dict(reason=reason,number=h.get('quotationNo'),amount=str(amount),unit=g.get('unit') or '',same=same))
     if row.get('suggestions'):
      counts['报价候选']+=1
      if len(row['suggestions'])>1:counts['多份报价']+=1
      elif row['suggestions'][0]['same'] is True:counts['同客户单价数值一致']+=1
      elif row['suggestions'][0]['same'] is False:counts['与单价数值不同']+=1
     else:counts['客户或渠道不符']+=1
  if row:output[k]=row
 return dict(counts=dict(counts),lines=output)

def build():
 def load(name):return json.loads((ROOT/('catalog-'+name+'.json')).read_text())
 path=ROOT/'orders-export.sqlite3'
 stat=path.stat()
 with closing(sqlite3.connect(path.as_uri()+'?mode=ro&immutable=1',uri=True)) as db:
  db.row_factory=sqlite3.Row
  q=load('oms.customerQuotation.query')
  if (ROOT/'catalog-history.json').exists():
   history=load('history')
   merged={h['quotationNo']:h for doc in sorted([history,q],key=lambda d:d['observed_at']) for h in doc['rows']}
   q=dict(rows=list(merged.values()),windows=q['windows']+history['windows'],observed_at=min(q['observed_at'],history['observed_at']))
  orders=load('quote-orders')['rows'] if (ROOT/'catalog-quote-orders.json').exists() else []
  types={r['priceFieldName']:r['priceTypeName'] for r in load('erp.pricetype.get')['rows']}
  matched=load('match')['records']
  report=join(db.execute('select * from lines'),matched,load('erp-goods.pricelist.get')['rows'],q['rows'],types,orders)
  report.update(verifiedCodes=True,quoteSheets=len(q['rows']),snapshot=[stat.st_ino,stat.st_size,stat.st_mtime_ns],windows=len(q['windows']),observed_at=q['observed_at'])
  for k,m in matched.items():
   if m.get('name_alert'):report['lines'].setdefault(k,{})['nameAlert']=m['brand']+' · 品名含'+m['name_alert']
   if m['reason']!='已匹配':report['lines'].setdefault(k,{})['exception']=m['reason']
  store(ROOT,'catalog-references.json',report)
  print(report['counts'],report['windows'])

def read(path):
 p=path.parent/'catalog-references.json'
 if not p.exists() or p.is_symlink() or p.stat().st_mode&0o077 or p.stat().st_size>15000000:return {}
 stat=path.stat()
 doc=json.loads(p.read_text())
 return doc if doc.get('verifiedCodes') and doc['snapshot']==[stat.st_ino,stat.st_size,stat.st_mtime_ns] else {}
if __name__=='__main__':build()
