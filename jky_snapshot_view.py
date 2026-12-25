"""Generate one private standalone HTML file from jky_local_catalog's read-only snapshots."""
from collections import Counter, defaultdict
from decimal import Decimal
from pathlib import Path
import argparse
import json
import os
import re
import subprocess
import tempfile

from invoice_aliases import Inventory, _same_spec

ROOT = Path(__file__).resolve().parent / 'data' / 'jky-private'
OUTPUT = '商品核对.html'
FIELDS = ('goodsNo','goodsName','skuBarcode','skuName','unitName')


def _text(row, field):
    value = row.get(field)
    return str(value).strip()[:512] if type(value) in (str,int) else ''


def _date(row, field):
    value = _text(row,field)
    return value if re.fullmatch(r'\d{4}-\d\d-\d\d(?:[ T]\d\d:\d\d(?::\d\d)?(?:\.\d+)?(?:Z|[+-]\d\d:\d\d)?)?',value) else ''


def _key(row):
    pair = [_text(row,k) for k in ('ownerId','skuId')]
    return ':'.join(pair) if all(re.fullmatch('[0-9]{1,40}',v) for v in pair) else ''


def _positive(value):
    return type(value) is int and 0 < value <= 10**13


def _read(folder, name):
    path = folder/(name+'.json')
    try:
        if path.is_symlink() or (path.exists() and not path.is_file()):
            raise ValueError
        obj = json.loads(path.read_text(encoding='utf-8'))
        if (not isinstance(obj,dict) or not isinstance(obj.get('rows'),list)
                or not all(isinstance(r,dict) for r in obj['rows'])):
            raise ValueError
        return obj
    except FileNotFoundError:
        return dict(rows=[],error='未下载')
    except (ValueError,OSError,RecursionError):
        return dict(rows=[],error='文件不可用')


def _retail(stock, rows):
    if not rows:
        return None,'缺零售价'
    if len(rows)!=1:
        return None,'零售价资料重复'
    row=rows[0]
    if any(_text(stock,k)!=_text(row,k) for k in FIELDS):
        return None,'价目商品资料不符'
    if any(_text(stock,k) and _text(row,k) and _text(stock,k)!=_text(row,k)
           for k in ('displayUnit','displaySpec')):
        return None,'价目展示规格不符'
    issue=row.get('issue')
    if issue in ('未匹配唯一有效价目','吉客云未返回零售价','原单位与展示单位不同，未换算'):
        return None,issue
    if issue or not all(_text(stock,k) for k in ('goodsName','goodsNo','skuBarcode','unitName')):
        return None,'价目资料待核'
    price=row.get('price1_cents')
    if type(price) is int and price==0:
        return None,'零售价为零'
    return (price,'') if _positive(price) else (None,'缺有效零售价')


def _quantity(rows):
    # Do not count a duplicated warehouse or a missing quantity as additional stock.
    keys=[_text(r,'warehouseId') for r in rows]
    values=[str(r.get('useQuantity')) for r in rows]
    if len(rows)>1 and (not all(keys) or len(set(keys))!=len(rows)):
        return ''
    if not all(re.fullmatch(r'-?\d{1,18}(?:\.\d{1,6})?',v) for v in values):
        return ''
    return format(sum(map(Decimal,values)),'f')


def build(stock, prices, sales):
    groups, retail = defaultdict(list),defaultdict(list)
    counts=Counter()
    for r in stock['rows']:
        if _key(r):
            groups[_key(r)].append(r)
        else:
            counts['bad_stock']+=1
    for r in prices['rows']:
        if _key(r) in groups:
            retail[_key(r)].append(r)
        else:
            counts['unlinked_prices']+=1
    products, rows, blocked = {},{},set()
    for key, variants in groups.items():
        first=variants[0]
        code,name,barcode,spec,unit = [_text(first,k) for k in FIELDS]
        sku='JKY:'+key
        p=dict(owner=key.split(':')[0],sku=sku,code=code,name=name,barcode=barcode,
               spec=_text(first,'displaySpec') or spec)
        products[sku]=p
        issues=[]
        if any(any(_text(v,k)!=_text(first,k) for k in (*FIELDS,'displaySpec','displayUnit'))
               for v in variants[1:]):
            issues.append('分仓资料不一致')
        if not name or not code:
            issues.append('品名或货号缺失')
        if issues:
            blocked.add(sku)
        price,issue=_retail(first,retail.get(key,[])) if not issues else (None,'')
        if issue and not prices.get('error'):
            issues.append(issue)
        rows[sku]=dict(p, retail=price, issues=issues, units=Counter(), means=Counter(),
                       unit=_text(first,'displayUnit') or unit, stock=_quantity(variants) if sku not in blocked else '',
                       latest='', matched=0, invalid=0)
    inventory=Inventory(products)
    exceptions=Counter()
    verified=0
    for line in sales['rows']:
        status=_text(line,'status')
        if status in {'5010','5020','5030','4121','4122'} or line.get('gift')==1:
            counts['excluded']+=1
            continue
        code=_text(line,'sku')
        source=dict(sku=code,goods_name=_text(line,'goods_name'),barcode=_text(line,'barcode'),spec=_text(line,'spec'))
        # Never let a name or a coincidental number in another field select an order's SKU.
        candidates=inventory.by_code.get(code,set())
        reason=''
        if not status or type(line.get('gift')) is not int or line['gift']!=0:
            reason='状态或赠品标识缺失'
        elif not code or not candidates:
            reason='货号未匹配'
        elif len(candidates)!=1:
            reason='多个货主或规格'
        else:
            sku=next(iter(candidates))
            p=products[sku]
            if sku in blocked or p['code']!=code:
                reason='货号或库存资料待核'
            else:
                keys,_,reason=inventory.lookup(source,code)
                if not reason and keys!=[sku]:
                    reason='规格未唯一匹配'
                if not reason and source['barcode'] and source['barcode']!=p['barcode']:
                    reason='条码不符或缺失'
                if not reason and source['spec'] and not _same_spec(source['spec'],p['spec']):
                    reason='规格不符或缺失'
        if reason:
            exceptions[(code,source['goods_name'],source['spec'],source['barcode'],reason)]+=1
            counts['unmatched']+=1
            continue
        if source['barcode'] and source['spec']:
            verified+=1
        row=rows[sku]
        row['matched']+=1
        counts['matched']+=1
        quantity,total,unit=(line.get(k) for k in ('qty','sale_cents','source_sale_unit_cents'))
        if not _positive(quantity) or not _positive(total):
            issue='缺数量或有效商品金额'
        elif unit is not None and (not _positive(unit) or unit*quantity!=total):
            issue='单价和行金额不符'
        elif total%quantity:
            issue='金额无法整分均摊'
        else:
            issue=''
            row['units' if unit is not None else 'means'][total//quantity]+=1
            row['latest']=max(row['latest'],_date(line,'day'))
            counts['direct' if unit is not None else 'derived']+=1
        if issue:
            row['invalid']+=1
            counts['invalid']+=1
            if issue not in row['issues']:
                row['issues'].append(issue)
    if verified:
        counts['verified_both']=verified
    for r in rows.values():
        values=set(r['units'])|set(r['means'])
        counts['priced']+=r['retail'] is not None
        if '零售价为零' in r['issues']:
            counts['zero_price']+=1
        counts['sold']+=bool(values)
        if len(values)>1:
            r['issues'].append('多种成交价')
        if r['retail'] and values-{r['retail']}:
            r['issues'].append('成交与零售不同')
        if not r['barcode']:
            r['issues'].append('缺条码')
        if not r['spec']:
            r['issues'].append('缺规格')
    ref=prices.get('reference')
    ref=ref if isinstance(ref,dict) else {}
    same_date=_date(stock,'end')==_date(prices,'end')
    return dict(stock_at=_date(stock,'end'),price_at=_date(ref,'observed_at') or _date(prices,'end'),
                sale_at=_date(sales,'observed_at') or _date(sales,'end'),start=_date(sales,'start'),end=_date(sales,'end'),
                price_error=prices.get('error') or ('已过期' if ref.get('state')=='stale' else
                    '价目源未就绪' if ref.get('state') not in (None,'ready') else
                    '库存批次不同' if not same_date else ''), sale_error=sales.get('error',''),
                stock_count=len(stock['rows']),sale_count=len(sales['rows']),counts=dict(counts),
                products=sorted(rows.values(),key=lambda r:(not bool(r['issues']),r['code'],r['sku'])),
                exceptions=[[*key,n] for key,n in exceptions.most_common()])


def export(folder):
    if folder.parent.is_symlink() or folder.is_symlink() or not folder.is_dir() or folder.stat().st_mode & 0o077:
        raise ValueError('请先下载库存到仅本机用户可读的私有目录。')
    stock=_read(folder,'stock')
    if not stock['rows']:
        raise ValueError('库存文件缺失、损坏或为空，请先下载库存。')
    result=build(stock,_read(folder,'prices'),_read(folder,'sales'))
    if not result['products']:
        raise ValueError('缺少有效的货主和规格 ID，请核对下载文件。')
    # Only projected product data is embedded. No client, account, or original invoice fields.
    payload=json.dumps(result,ensure_ascii=False,separators=(',',':')).replace('<','\\u003c')
    with tempfile.NamedTemporaryFile('w',encoding='utf-8',dir=folder,delete=False) as f:
        f.write(HTML.replace('__DATA__',payload))
    target=folder/OUTPUT
    os.replace(f.name,target)
    return target


def main():
    parser=argparse.ArgumentParser(description='本机离线商品核对，仅生成只读网页。')
    parser.add_argument('--open',action='store_true')
    args=parser.parse_args()
    try:
        path=export(ROOT)
    except (ValueError,OSError) as exc:
        raise SystemExit(str(exc) if isinstance(exc,ValueError) else '无法生成本地核对页，请检查目录权限。') from None
    print('已生成本机离线页面',path)
    if args.open:
        subprocess.run(['/usr/bin/open',str(path)],check=True)


HTML=r'''<!doctype html>
<html lang="zh-CN"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<meta http-equiv="Content-Security-Policy" content="default-src 'none'; script-src 'unsafe-inline'; style-src 'unsafe-inline'; base-uri 'none'; form-action 'none'">
<title>禾序 · 吉客云商品核对</title>
<style>
*{box-sizing:border-box}body{margin:0;background:#f4f7f6;color:#152e29;font:14px/1.6 -apple-system,BlinkMacSystemFont,"PingFang SC",sans-serif;font-variant-numeric:tabular-nums}
main{width:min(1420px,95%);margin:24px auto}header,nav,footer,.tools{display:flex;align-items:center;flex-wrap:wrap;gap:8px}header,footer{justify-content:space-between}
h1{font-size:26px;margin:0;font-weight:650}.tag{font-weight:600;color:#086653;background:#e0f2eb;padding:5px 11px;border-radius:8px}
small,.muted{display:block;color:#60726d;font-size:13px;font-weight:400}
.panel,section{background:white;border:1px solid #dde6e1;border-radius:14px;overflow:hidden}
section{display:grid;grid-template-columns:repeat(4,1fr);margin:18px 0 8px}section div{padding:12px 18px;border-right:1px solid #edf1ef}
section strong{display:block;font-size:23px;letter-spacing:-.5px}section div:last-child{border:none}
#notes{color:#8b511b;margin:6px 0}nav{border-bottom:1px solid #dae5e1;justify-content:space-between;padding:13px 16px}
input,select,button{font:inherit;min-height:36px;border:1px solid #d9e2df;background:#fff;border-radius:8px;padding:5px 12px;color:#274842}
input{width:clamp(200px,29vw,420px);max-width:100%}button{cursor:pointer;font-weight:550}button:disabled{opacity:.45;cursor:default}button[aria-pressed=true]{background:#126654;color:white;border-color:#126654}
.view{overflow:auto;max-height:61vh}table{width:100%;border-collapse:separate;border-spacing:0;min-width:890px;text-align:left}
thead{position:sticky;top:0;z-index:1}th{color:#566e67;background:#f7faf8;font-size:13px;white-space:nowrap}
th,td{padding:10px 15px;border-bottom:1px solid #edf1ef;vertical-align:top}td:first-child{max-width:320px;overflow-wrap:anywhere}tbody tr:hover{background:#f6fbf9}
td{max-width:240px;overflow-wrap:anywhere}td span{display:inline-block;background:#fff4e7;color:#945017;border-radius:6px;padding:1px 6px;margin:1px;font-size:12px}
.ok{color:#126654}.number{text-align:right}summary{cursor:pointer;color:#126654}footer{padding:12px 16px}aside{padding:12px 4px;font-size:13px;color:#5c716a}
@media(max-width:780px){section{grid-template-columns:1fr 1fr}section div{padding:10px}h1{font-size:22px}nav{padding:10px}input{width:100%}}
</style></head><body><main>
<header><div><h1>吉客云商品核对</h1><small id="times"></small></div><div class="tag">本机只读 · 禾序 ERP</div></header>
<section id="stats"></section>
<div id="notes"></div>
<div class="panel"><nav><div class="tools"><button id="products">库存商品</button><button id="other">未匹配订单</button></div>
<div class="tools"><input type="search" id="q" aria-label="搜索商品" placeholder="品名、货号、条码、规格或 ID">
<select id="scope" aria-label="筛选商品"><option value="all">全部商品</option><option value="issues">只看差异</option><option value="different">多价或不同价</option><option value="invalid">订单金额待核</option><option value="zero">零售价为零</option><option value="missing">缺价或价目待核</option><option value="sold">有成交价</option><option value="noSales">无可核对成交价</option></select></div></nav>
<div class="view" id="view"><table><thead id="head"></thead><tbody id="rows"></tbody></table></div>
<footer><small id="summary" aria-live="polite"></small><div class="tools"><button id="prev">上一页</button><span id="page"></span><button id="next">下一页</button></div></footer>
</div>
<aside><div id="coverage"></div><strong>参考零售价</strong> 仅来自吉客云 price1。<strong>订单单价</strong> 按原单单价与行金额核对。<strong>行均价</strong> 仅在原单无单价且商品金额能按数量整分均摊时展示。三者均不能代替供货成本。多个价格可能来自不同时间或促销，保留各价及行数，不自动改价。<br>
库存按货主 ID 和规格 ID 合并。零售价为零的商品单独列出，不计作可用参考价。订单只按唯一货号及可核对的条码、规格匹配。取消、取消中和赠品已排除。破折号表示无可用数据。下载更新后重新打开本机启动器。</aside>
</main>
<script type="application/json" id="data">__DATA__</script>
<script>
const $=id=>document.getElementById(id),data=JSON.parse($('data').textContent),C=data.counts,N=data.products.length;
const f=n=>(n||0).toLocaleString('zh-CN'),esc=s=>String(s||'—').replaceAll('&','&amp;').replaceAll('<','&lt;').replaceAll('>','&gt;');
const money=n=>n?'¥'+(Number(n)/100).toLocaleString('zh-CN',{minimumFractionDigits:2,maximumFractionDigits:2}):'—';
const item=(k,num,hint)=>'<div><small>'+k+'</small><strong>'+num+'</strong><small>'+hint+'</small></div>';
$('times').textContent='库存截至 '+(data.stock_at||'未知')+'　零售价 '+(data.price_at||data.price_error||'时间未知')+'　订单同步 '+(data.sale_at||data.sale_error||'时间未知');
$('stats').innerHTML=item('库存规格',f(N),f(data.stock_count)+' 条库存记录')+item('有参考零售价',f(C.priced)+' / '+f(N),f(C.zero_price)+' 个零价 · '+f(N-(C.priced||0)-(C.zero_price||0))+' 个缺价或待核')+item('有成交单价或行均价',f(C.sold)+' / '+f(N),f(C.direct)+' 行原单单价 · '+f(C.derived)+' 行均价')+item('订单商品行匹配',f(C.matched)+' / '+f(data.sale_count-(C.excluded||0)),f(C.unmatched)+' 行未匹配 · '+f(C.invalid)+' 行金额待核');
$('notes').textContent=[data.price_error&&'零售价 · '+data.price_error,data.sale_error&&'订单 · '+data.sale_error,C.bad_stock&&f(C.bad_stock)+' 条库存缺有效 ID',C.unlinked_prices&&f(C.unlinked_prices)+' 行价目找不到对应库存'].filter(Boolean).join('　');
$('coverage').textContent=data.sale_error?'订单未覆盖，当前仅展示库存及可用价目。':'订单修改时间范围 '+(data.start||'起始未知')+' 至 '+(data.end||'结束未知')+'　'+f(data.sale_count)+' 行，排除赠品及取消相关 '+f(C.excluded)+' 行。已匹配行中，订单同时提供条码和规格并核实的有 '+f(C.verified_both)+' 行，其余按唯一货号和已有资料对应。';
let other=false,page=1,filtered=[],limit=40;
function display(prices){
 const list=Object.entries(prices).sort((a,b)=>Number(a[0])-Number(b[0])).map(([p,n])=>money(p)+' × '+f(n)+' 行');
 return list.length>1?'<details><summary>'+list.length+' 种价格</summary>'+list.join('<br>')+'</details>':list[0]||'—';
}
function product(r){
 return '<tr><td><b>'+esc(r.name)+'</b><small>'+esc(r.code)+' · '+esc(r.spec)+'</small></td><td>'+esc(r.barcode)+'<small>货主 / 规格 ID　'+esc(r.sku.slice(4).replace(':',' / '))+'</small></td><td>'+esc(r.stock)+' '+esc(r.unit)+'</td><td>'+money(r.retail)+'</td><td>'+display(r.units)+'</td><td>'+display(r.means)+'</td><td>'+f(r.matched)+' 行'+(r.invalid?'<small>'+f(r.invalid)+' 行金额待核</small>':'')+'<small>'+esc(r.latest)+'</small></td><td>'+(r.issues.length?r.issues.map(s=>'<span>'+esc(s)+'</span>').join(''):'<b class="ok">'+(r.matched?'已核对':'无匹配订单')+'</b>')+'</td></tr>';
}
function render(){
 const pages=Math.max(1,Math.ceil(filtered.length/limit));
 $('head').innerHTML='<tr>'+(other?['订单品名','货号','规格','条码','未匹配原因','订单行数']:['商品 / 货号 / 规格','条码 / 库存标识','可用库存','参考零售价','订单单价','行均价','匹配 / 最近有效日','差异']).map(s=>'<th>'+s+'</th>').join('')+'</tr>';
 $('rows').innerHTML=filtered.slice((page-1)*limit,page*limit).map(r=>other?'<tr>'+[r[1],r[0],r[2],r[3],r[4],r[5]].map(s=>'<td>'+esc(s)+'</td>').join('')+'</tr>':product(r)).join('')||'<tr><td colspan="8">没有符合条件的记录</td></tr>';
 $('summary').textContent='共 '+f(filtered.length)+(other?' 组未匹配商品':' 个规格');
 $('page').textContent=page+' / '+pages;
 $('prev').disabled=page<=1;$('next').disabled=page>=pages;$('view').scrollTop=0;
}
function refresh(){
 const query=$('q').value.trim().toLowerCase().split(/\s+/),scope=$('scope').value;
 $('products').setAttribute('aria-pressed',!other);$('other').setAttribute('aria-pressed',other);
 $('scope').hidden=other;
 filtered=(other?data.exceptions:data.products).filter(r=>{
   if(!other&&!(scope==='all'||scope==='issues'&&r.issues.length||scope==='different'&&r.issues.some(s=>s.includes('成交'))||scope==='invalid'&&r.invalid||scope==='zero'&&r.issues.includes('零售价为零')||scope==='missing'&&!r.retail&&!r.issues.includes('零售价为零')||scope==='sold'&&r.matched>r.invalid||scope==='noSales'&&r.matched===r.invalid))return false;
   const raw=(other?r:[r.code,r.sku,r.name,r.barcode,r.spec,r.issues.join(' ')]).join(' ').toLowerCase();
   return query.every(q=>raw.includes(q));
 });
 page=1;render();
}
$('products').onclick=()=>{other=false;refresh()};$('other').onclick=()=>{other=true;refresh()};
$('q').oninput=refresh;$('scope').onchange=refresh;$('prev').onclick=()=>{page--;render()};$('next').onclick=()=>{page++;render()};refresh();
</script></body></html>'''


if __name__=='__main__':
    main()
