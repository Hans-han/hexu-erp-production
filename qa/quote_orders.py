"""Read only orders with relevant quoted products. No address or buyer contacts."""
import json,sqlite3,sys
from contextlib import closing
from qa.jky_catalog_read import ROOT,api,connect,extract,save
from order_snapshot import source_key
from jky_order_audit import _data,CODE
from qa.quote_history import collect,dt

HEAD='tradeNo tradeId onlineTradeNo tradeStatus tradeTime isDelete chargeCurrencyCode customerCode shopId'.split()
ITEM='subTradeId sourceTradeNo goodsNo specId specName sellCount sellPrice unit isGift'.split()
def targets():
 quotes=json.loads((ROOT/'catalog-history.json').read_text())['rows']
 codes={(g.get('goodsNo'),str(g.get('skuId'))) for h in quotes if h.get('quotationStatusExplain')=='已生效' for g in h['items']}
 matches=json.loads((ROOT/'catalog-match.json').read_text())['records']
 with closing(sqlite3.connect((ROOT/'orders-export.sqlite3').as_uri()+'?mode=ro&immutable=1',uri=True)) as db:
  # Prioritize the previous same-name leads for disproof, never for approval.
  names={h['customerName'] for h in quotes if h.get('customerName')}
  channels={source_key('jackyun.sale.export','channel',n) for n in names}
  leads,others=[],[]
  for n,k,s,c,shop in db.execute('select order_no,line_id,sku,source_client,source_shop_key from lines order by ordered_at desc'):
   if (s,matches[k]['skuId']) in codes and CODE.fullmatch(n):
    (leads if c in names or shop in channels else others).append(n)
  return list(dict.fromkeys(leads+others))
def fetch(read,numbers):
 rows=[]
 for i in range(0,len(numbers),40):
  batch=numbers[i:i+40]
  response=read(api.SALES,dict(pageIndex=0,pageSize=len(batch)+1,tradeNo=','.join(batch),scrollId='',fields=','.join(HEAD+['goodsDetail.'+k for k in ITEM]+['scrollId'])))
  result=_data(response,api.SALES)['trades']
  if not result or len(result)>len(batch) or any(o['tradeNo'] not in batch for o in result):raise ValueError('销售单范围不符')
  rows.extend(dict(extract(o,HEAD),items=[extract(g,ITEM) for g in o['goodsDetail']]) for o in result)
  if i%400==0:save('quote-orders',rows,requested=len(numbers))
  print('read',len(rows),'customer codes',sum(bool(x.get('customerCode')) for x in rows),flush=True)
 save('quote-orders',rows,requested=len(numbers))
if __name__=='__main__':
 read=connect()
 if len(sys.argv)>1:collect(read,[dt.date.fromisoformat(x) for x in sys.argv[1:]])
 numbers=targets()
 print('eligible',len(numbers),flush=True)
 if numbers:fetch(read,numbers)
