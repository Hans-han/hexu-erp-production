"""Read only the selected business columns of Jackyun merged exports."""
from qa.month_export import E, ZipFile, Path, ROOT, collections, Decimal, sqlite3, json
from jky_local_catalog import store
from collections import Counter,defaultdict
def read(file,keys,sheet=1,*,optional=()):
 required=set(keys)
 allowed=required.union(optional)
 with ZipFile(file) as z,z.open('xl/worksheets/sheet%d.xml'%sheet) as stream:
  cols=None
  for _,row in E.iterparse(stream):
   if not row.tag.endswith('}row'):continue
   if cols is None:
    cols={c.get('r').rstrip('0123456789'):''.join(c.itertext()).strip() for c in row if ''.join(c.itertext()).strip() in allowed}
    if len(cols)!=len(set(cols.values())) or not required.issubset(cols.values()):raise ValueError('导出缺列或重复列')
   else:
    values=dict.fromkeys(cols.values(),'')
    for c in row:
     col=c.get('r').rstrip('0123456789')
     if col in cols:
      if c.get('t')=='s' or c.find('{*}f') is not None:raise ValueError('非原始导出')
      values[cols[col]]=''.join(c.itertext()).strip()
    yield values
   row.clear()
def collect(qfile,sfile):
 if list(read(qfile,['阶梯报价'],2)):raise ValueError('含阶梯价，需核对数量区间')
 qs=list(read(qfile,'客户报价单号 客户编号 销售渠道 有效时间（起） 有效时间（止） 作废时间 状态 货品状态 货品编号 货品条码 规格 单位 报价'.split()))
 ss=list(read(sfile,'订单编号 网店订单号 订单状态 客户编号 销售渠道 货品编号 规格 数量 单价 赠品'.split()))
 store(ROOT,'quote-web.json',dict(quotes=qs,orders=ss))
def load():
 d=json.loads((ROOT/'quote-web.json').read_text())
 return d['quotes'],d['orders']
if __name__=='__main__':
 import sys
 collect(*sys.argv[1:])

def check(q,s):
 # Export filtered by 下单时间, 2026-11-25 through 2026-12-24 Beijing.
 by=defaultdict(list)
 clients=set()
 for r in q:
  if r['状态']!='已生效' or r['作废时间'] or r['货品状态']!='未修改':continue
  if r['有效时间（起）']>'2026-11-25 00:00:00' or (r['有效时间（止）'] and r['有效时间（止）']<'2026-12-24 23:59:59'):
   raise ValueError('有效期仅覆盖部分月份，须逐笔核对下单时间')
  if r['客户编号'] and r['货品编号']:
   clients.add(r['客户编号'])
   by[r['客户编号'],r['货品编号']].append(r)
 stats=Counter()
 groups=defaultdict(Counter)
 out=[]
 for x in s:
  if '取消' in x['订单状态'] or x['赠品']!='否':continue
  c=x['客户编号']
  price=Decimal(x['单价'])
  offers=[r for r in by[c,x['货品编号']] if (not r['销售渠道'] or r['销售渠道']==x['销售渠道']) and
           (r['规格']==x['规格'] if r['规格'] else not r['货品条码']) and Decimal(r['报价'])>0]
  state='待确认客户' if not c else '客户无报价' if c not in clients else '无对应商品报价' if not offers else '多份报价' if len(offers)>1 else '一致' if price==Decimal(offers[0]['报价']) else '价差'
  stats[state]+=1
  if c in clients:groups[c][state]+=1
  out.append((x,state,offers[0] if len(offers)==1 else None))
 return stats,groups,out

def publish():
 q,s=load()
 if len(q)!=121 or len(s)!=24105 or len(set(x['客户报价单号'] for x in q))!=17:raise ValueError('仅用于本次已确认时间范围的导出')
 stats,groups,out=check(q,s)
 print('active',len(out),len(set(x['订单编号'] for x,_,_ in out)),stats,dict(groups))
 print('zero',Counter(state for x,state,_ in out if Decimal(x['单价'])==0))
 print('diff',Counter((x['货品编号'],x['单价'],r['报价']) for x,state,r in out if state=='价差'))

 path=ROOT/'orders-export.sqlite3'
 data=json.loads((ROOT/'catalog-references.json').read_text())
 stat=path.stat()
 assert data['snapshot']==[stat.st_ino,stat.st_size,stat.st_mtime_ns]
 idx=defaultdict(list)
 def key(n,w,k,spec,qty):
  return n,w,k,spec,Decimal(str(qty))
 for x,state,r in out:
  idx[key(*(x[k] for k in ('订单编号','网店订单号','货品编号','规格','数量')))].append((x,state,r))
 with sqlite3.connect(path.as_uri()+'?mode=ro&immutable=1',uri=True) as db:
  db.row_factory=sqlite3.Row
  rows=list(db.execute('select * from lines'))
 def localkey(y):return key(*(y[k] for k in ('order_no','web_order_no','sku','spec','qty')))
 freq=Counter(map(localkey,rows))
 counts=Counter()
 for v in data['lines'].values():
  v.pop('suggestions',None)
  v.pop('quoteState',None)
 for y in rows:
  k=localkey(y)
  if freq[k]!=1 or len(idx[k])!=1 or not k[1] or y['gift']:continue
  x,state,r=idx[k][0]
  if y['source_sale_unit_cents']!=Decimal(x['单价'])*100:continue
  counts[state]+=1
  v=data['lines'].setdefault(y['line_id'],{})
  v['quoteState']=state
  if r:
   v['suggestions']=[dict(number=r['客户报价单号'],amount=str(r['报价']),unit=r['单位'],same=state=='一致',reason='吉客云客户编号、双单号与商品已核对')]
 print('linked',counts)
 data.update(quoteSheets=len({x['客户报价单号'] for x in q}),webCounts=dict(stats),linkedCounts=dict(counts))
 data['counts'].update({'已核对客户编码':len(out)-stats['待确认客户'],'有效报价覆盖商品行':stats['一致']+stats['价差'],'报价候选':counts['一致']+counts['价差']})
 store(ROOT,'catalog-references.json',data)
if __name__=='__main__':publish()
