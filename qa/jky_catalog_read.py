"""Local-only Jackyun directory reads. No user supplied URLs, secrets or writes."""
import json,subprocess,sys
from contextlib import closing
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
import jackyun_api as api
from jky_local_catalog import ROOT,store
SKU='erp-goods.goods.sku.search'
PRICE='erp-goods.pricelist.get'
QUOTE='oms.customerQuotation.query'
DETAIL='oms.customerQuotation.queryOrderGoods'
ORDER='oms.customerQuotation.queryOrder'
BRAND='erp.brand.get'
TYPES='erp.pricetype.get'
RECEIPTS='erp.storage.goodsdocin.v2'
CRM='crm.customer.list.customized'
INBOUND='erp-busiorder.goodsdocin.search'
def _read(app,method,params,*,history=False):
 if method not in (SKU,PRICE,QUOTE,DETAIL,ORDER,BRAND,TYPES,api.SALES,RECEIPTS,CRM,INBOUND,'erp.purch.get'):
  raise ValueError('只允许读取吉客云目录与销售单')
 from qa import jky_budget as meter
 body=api._body(method,params,app)
 day=meter.budget(ROOT,action="reserve",history=history)["day"]
 with closing(api.gateway(25)) as conn:
  conn.request('POST',api.PATH,body=body,headers={'Accept':'application/json',
    'Accept-Encoding':'identity','Content-Type':'application/x-www-form-urlencoded; charset=UTF-8'})
  with closing(conn.getresponse()) as res:
   if res.status!=200 or res.getheader('Content-Encoding','identity').lower()!='identity':
    raise OSError('吉客云目录查询连接异常')
   raw=res.read(16000001)
   if not raw or len(raw)>16000000 or res.getheader('Content-Length',str(len(raw)))!=str(len(raw)):
    raise ValueError('吉客云目录响应长度异常')
 return meter.check(ROOT,json.loads(raw,object_pairs_hook=api._unique,parse_float=str,
                                    parse_constant=api._reject_constant),day)

def connect(*,history=False):
 raw=subprocess.run(['/usr/bin/security','find-generic-password','-s','com.hexu.erp.jackyun.readonly','-a','Test erp','-w'],capture_output=True,timeout=900)
 if raw.returncode:raise RuntimeError('钥匙串未授权')
 app=json.loads(raw.stdout)
 def read(method,params):
  return _read(app,method,params,history=history)
 return read

import datetime as dt
import time
from jky_order_audit import PRICE_FIELDS,PRICE_KEYS

def save(m,rows,**info):
 store(ROOT,'catalog-'+m+'.json',dict(observed_at=api.datetime.now(api.BEIJING).isoformat(),rows=rows,**info))
 print(m,len(rows),flush=True)

def extract(row,keys):
 return {k:row[k] for k in keys if k in row and not isinstance(row[k],(dict,list))}

def page(read,m,p):
 d=read(m,p)
 if m==QUOTE and str(d.get('code'))=='0' and d.get('msg')=='未查询到符合条件的报价单或报价单货品':return [],{}
 if str(d.get('code'))!='200':
  print(m,'查询未成功',flush=True)
  raise ValueError('查询未成功 '+str(d.get('code')))
 r=d.get('result') or {}
 a=r.get('data')
 if m==TYPES and isinstance(a,dict):a=a.get('pricetypelist')
 if not isinstance(a,list):
  print(m,'响应缺少明细',list(r)[:10],str(r.get('pageInfo'))[:130],flush=True)
  raise ValueError('缺少明细')
 return a,r.get('pageInfo') or {}

def fetch(read,m):
 rows=[]
 if m==PRICE:
  types,_=page(read,TYPES,{'bizData':'{}'})
  save(TYPES,[extract(t,['priceFieldName','priceTypeName']) for t in types])
  active={t['priceFieldName'] for t in types if t.get('priceFieldName') in PRICE_KEYS}
  cols=','.join(k for k in PRICE_FIELDS.split(',') if k not in PRICE_KEYS or k in active or k=='minPrice')
 elif m==SKU:cols='goodsId,goodsName,goodsNo,skuId,skuNo,skuName,skuBarcode,brandName,brandId,isBlockup,isPackageGood,cateName,retailPrice'
 else:cols='brandId,brandNameCn,brandNameEn,brandCode,isBlockup,isDelete'
 for i in range(120):
  p=dict(pageIndex=i,pageSize=100,cols=cols)
  if m==PRICE:p.update(isDeletes='0',isCurrentActive=1)
  if m==BRAND:p={'brandNameEn':'','brandNameCn':'','needTotal':True}
  a,info=page(read,m,p)
  a=[extract(x,cols.split(',')) for x in a]
  if a and rows and a[0]==rows[0]:raise ValueError('重复分页')
  rows.extend(a)
  if not a or m==BRAND or len(rows)==info.get('total'):break
  time.sleep(.15)
 else:raise ValueError('超出分页上限')
 if not rows or info.get('total') not in (None,0,len(rows)):raise ValueError('未取完整')
 save(m,rows)

def quotes(read,rows,windows,field,on=None):
 import sqlite3
 from contextlib import closing
 if on:start=end=on
 else:
  with closing(sqlite3.connect((ROOT/'orders-export.sqlite3').as_uri()+'?mode=ro',uri=True)) as db:
   start,end=[dt.date.fromisoformat(x[:10]) for x in db.execute('select min(ordered_at),max(ordered_at) from lines').fetchone()]
 head='quotationId quotationNo customerId customerName currencyCode quotationStatus quotationStatusExplain expirydateBegin expirydateEnd invalidTime priceFieldName priceTypeName channelId channelName quotationType'.split()
 detail='quotationId id skuId goodsId goodsNo goodsName barcode skuName quotedPrice sellPrice unit discountRate taxRate editStatusExplain'.split()
 day=start
 while day<=end:
  last=min(end,day+dt.timedelta(days=6))
  for i in range(60):
   params=dict(expirydateBegin=str(day)+' 00:00:00',expirydateEnd=str(last)+' 23:59:59',
    pageInfo=dict(pageSize=100,pageIndex=i),cols=','.join(['customerCode','quotationModeExplain']+['tradeQuotation.'+k for k in head]),goodsCols=','.join(detail))
   params['cols']=params['cols'].split(',')
   params['goodsCols']=params['goodsCols'].split(',')
   a,info=page(read,QUOTE,params)
   print(day,last,i,len(a),info.get('total'),flush=True)
   for x in a:
    h=extract(x['tradeQuotation'],head)
    key=h.get('quotationId') or h.get('quotationNo')
    if not key:raise ValueError('缺少报价单号')
    rows[key]=dict(h,customerCode=x.get('customerCode'),mode=x.get('quotationModeExplain'),items=[extract(g,detail) for g in x.get('tradeQuotationGoodsDtoList') or []])
   if not a or len(a)<100 or info.get('total')==(i+1)*100:break
  else:raise ValueError('报价超限')
  windows.append([field,str(day),str(last)])
  day=last+dt.timedelta(days=1)


def query_quotes(read):
 rows={}
 windows=[]
 for startkey,endkey in [('gmtCreateBegin','gmtCreateEnd'),('expirydateBegin','expirydateEnd'),('quoteTimeBegin','quoteTimeEnd')]:
  def adapted(method,params):
   params[startkey]=params.pop('expirydateBegin')
   params[endkey]=params.pop('expirydateEnd')
   d=read(method,params)
   if str(d.get('code'))=='200' and isinstance(d.get('result'),dict) and d['result'].get('data') is None:
    print('报价返回结构',list(d['result']),str(d['result'].get('pageInfo'))[:80],flush=True)
   return d
  print(startkey,flush=True)
  quotes(adapted,rows,windows,startkey)
 save(QUOTE,list(rows.values()),windows=windows)
if __name__=='__main__':
 read=connect()
 failed=False
 for m in ([QUOTE] if '--quotes' in sys.argv else [PRICE,QUOTE] if '--prices' in sys.argv else [SKU,BRAND,PRICE,QUOTE]):
  try:
   if m==QUOTE:query_quotes(read)
   else:fetch(read,m)
  except Exception as e:
   failed=True
   print(m,type(e).__name__,flush=True)
 if failed:raise SystemExit(1)
 from qa import catalog_match,catalog_prices
 catalog_match.publish()
 catalog_prices.build()
