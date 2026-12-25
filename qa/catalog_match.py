"""Offline match by exact product and variant. Never update order prices."""
import sys,json,sqlite3,collections
from pathlib import Path
from xml.etree import ElementTree as ET
from zipfile import ZipFile
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from jky_local_catalog import ROOT,store
from datetime import datetime
import jackyun_api as api

def master(file):
 with ZipFile(file) as z:
  if z.getinfo('xl/worksheets/sheet1.xml').file_size>32000000:raise ValueError('文件过大')
  rows=ET.fromstring(z.read('xl/worksheets/sheet1.xml')).findall('.//{*}row')
  def cells(r):
   if any(c.get('t')=='s' or c.find('{*}f') is not None for c in r):raise ValueError('请使用原始货品导出')
   return {e.get('r').rstrip('0123456789'):''.join(e.itertext()).strip() for e in r}
  headers=cells(rows[0])
  keys={v:k for k,v in headers.items()}
  return [{field:r.get(keys[label],'') for field,label in [('goodsNo','货品编号'),('goodsName','货品名称'),('brandName','品牌'),('isBlockup','停用')]} for r in map(cells,rows[1:])]
def orders():
 with sqlite3.connect((ROOT/'orders-export.sqlite3').as_uri()+'?mode=ro&immutable=1',uri=True) as c:
  c.row_factory=sqlite3.Row
  return [dict(r) for r in c.execute('select line_id,order_no,sku,goods_name,source_brand,spec,barcode,source_client,ordered_at,status,gift from lines')]

def calculate(lines,goods,variants):
 catalog=collections.defaultdict(set)
 for g in goods:
  catalog[g['goodsNo']].add((g['goodsName'],g.get('brandName') or '',str(g.get('isBlockup','0'))))
 skus=collections.defaultdict(list)
 for row in variants:
  skus[row['goodsNo']].append(row)
 def classify(x):
  code=x['sku']
  if not code:return '缺货号',None
  if code not in catalog:return '档案未命中',None
  if len(catalog[code])!=1:return '档案不唯一',None
  name,brand,stop=next(iter(catalog[code]))
  if stop not in ('否','0','False'):return '已停用',None
  if name!=x['goods_name']:return '品名不同',None
  options=[v for v in skus[code] if v['goodsName']==name and v.get('skuName')==x['spec'] and
           (not x['barcode'] or v.get('skuBarcode')==x['barcode']) and v.get('skuId')]
  if len(options)!=1:return '规格或条码未唯一匹配',None
  v=options[0]
  if x['source_brand'] and brand and brand!=x['source_brand']:return '品牌冲突',v
  if not brand:return '档案缺品牌',v
  if x.get('combo_role')=='parent':return '组合装需核对',v
  return '已匹配',v
 stats=collections.Counter()
 unmatched=collections.Counter()
 records={}
 good=set()
 bad=set()
 for x in lines:
  reason,v=classify(x)
  stats[reason]+=1
  sku=x['sku']
  rec={'reason':reason,'skuId':str(v['skuId']) if v else ''}
  if reason=='已匹配':
   rec.update(brand=next(iter(catalog[sku]))[1])
   good.add(x['order_no'])
  else:
   bad.add(x['order_no'])
   unmatched[(reason,sku,x['goods_name'],x['spec'])]+=1
  records[x['line_id']]=rec
 return dict(counts=dict(stats),all_lines=len(lines),product_lines=sum(bool(r['skuId']) for r in records.values()),
  all_orders=len(good|bad),matched_orders=len(good-bad),records=records,exceptions=unmatched.most_common())


def audit_names(lines,result,labels):
 flagged=collections.Counter()
 for x in lines:
  item=result['records'][x['line_id']]
  name=item.get('brand')
  if not name or name in x['goods_name']:continue
  other=sorted({v for v in labels if v and v not in name and v in x['goods_name']})
  if other:
   item['name_alert']=' / '.join(other)
   flagged[(name,item['name_alert'])]+=1
 return flagged

def publish(root=ROOT):
 doc=json.loads((root/'catalog-erp-goods.goods.sku.search.json').read_text())
 rows=doc['rows']
 ids={str(x['skuId']) for x in rows}
 if not rows or len(ids)!=len(rows) or 'None' in ids:raise ValueError('SKU 不完整或重复')
 lines=orders()
 result=calculate(lines,rows,rows)
 brands={}
 for row in rows:
  if row.get('brandId') and row.get('brandName'):
   brands[str(row['brandId'])]=row['brandName']
 registry=json.loads((root/'catalog-erp.brand.get.json').read_text())['rows']
 valid={str(x['brandId']):x['brandNameCn'] for x in registry if not x.get('isDelete') and not x.get('isBlockup')}
 if any(valid.get(k)!=v for k,v in brands.items()):raise ValueError('品牌字典与货品档案不一致')
 print(audit_names(lines,result,valid.values()))
 store(root,'catalog-brands.json',dict(observed_at=doc['observed_at'],brands=brands))
 store(root,'catalog-match.json',result)
 grouped=collections.defaultdict(list)
 for r in rows: grouped[r['goodsNo']].append(r)
 index={}
 for code,vs in grouped.items():
  v=vs[0]
  if (not v.get('brandName') or any(x.get('isBlockup') or x['brandName']!=v['brandName'] or x['goodsName']!=v['goodsName'] for x in vs)):continue
  index[code]=dict(name=v['goodsName'],brand=v['brandName'],observed_at=doc['observed_at'],
     variants=[dict(spec=x['skuName'],barcode=x['skuBarcode'],skuId=str(x['skuId'])) for x in vs])
 store(root,'product_brands.json',index)
 print({k:v for k,v in result.items() if k not in ('records','exceptions')},len(brands),len(result['exceptions']))
if __name__=='__main__':publish()
