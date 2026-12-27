/* Isolated markup tests. The scanner and network are never invoked. */
const assert=require('node:assert/strict')
const path=require('node:path'),fs=require('node:fs'),Module=require('node:module')
const React=require('react'),{renderToStaticMarkup}=require('react-dom/server')
const {transformSync}=require('esbuild')
const entry=path.join(__dirname,'../src/SystemStructure.jsx')
const mod=new Module(entry,module)
mod.filename=entry
mod.paths=module.paths
const src={state:'missing'}
const orders={coverage_end:'2026-12-24 23:59:59',start:'2026-06-25 00:00:00',stale:true}
let transit={state:'ready',start:'2026-11-25',end:'2026-12-24',coverage_end:orders.coverage_end,eligible:120,candidates:15,matched:11,differences:3,variance_cents:2000,conflicts:1,orders:13,skus:4,tax_pending:9,tax_verified:2}
let rehearsal=false,calls=[],finance={}
const useRead=api=>{
 calls.push(api)
 if(api==='/api/local-structure')return {data:{rehearsal,orders,sources:{ads:src,stock:src,'finance-history':src,'invoice-web-screen':src}}}
 if(api==='/api/local-transit-quotes')return {data:transit}
 if(api==='/api/local-finance-evidence')return {data:finance}
 throw Error('unexpected request '+api)
}
mod.require=name=>{
 if(name==='./liveApi.js')return {useRead}
 if(name==='./ui.jsx')return {money:v=>'¥'+(v/100).toFixed(2),number:n=>Number.isFinite(n)?String(n):'—',Tabs:()=>null,Button:({children})=>children}
 if(name.startsWith('./'))return {}
 return require(name)
}
mod._compile(transformSync(fs.readFileSync(entry,'utf8'),{loader:'jsx',format:'cjs'}).code,entry)
const render=tab=>renderToStaticMarkup(React.createElement(mod.exports.default,{session:{},memory:{mapTab:tab}}))
const result={start:transit.start,end:transit.end,state:'ready',coverage_end:orders.coverage_end,orders:10,lines:22,sendable:0,finance_ready:0,
  supplier_quotes:1,supplier_quote_lines:2,supplier_quote_covered:7,supplier_quote_direct:3,supplier_quote_restored:4,
  supplier_quote_warnings:2,supplier_groups:[{sku:'00123',name:'示例商品',spec:'2件',unit:'套',reference:'5.10',
    lines:7,warnings:2,issues:{'商品单位与交易单位不一致':2}}],missing:{purchase:19,invoice_request:14},private_docs:'NOT-AN-AGGREGATE'}
finance=result
const text=render('data')
assert.deepEqual(calls,['/api/local-structure','/api/local-finance-evidence','/api/local-transit-quotes'])
for(const label of ['SKU 00123','含税参考 ¥5.10 / 套','商品单位与交易单位不一致 2 行','商品关联 7 行','直接对应 3 行','库存档案补齐 4 行','其中 2 行有原单差异','不能代替实际采购成本','逐行采购凭证','19 行','可新送审 0 行'])assert.ok(text.includes(label),label)
assert.ok(!text.includes(result.private_docs))
for(const label of ['原单金额减报价为 ¥20.00，不含冲突行','找到报价 15 行','金额一致 11 行','有价差 3 行','资料冲突 1 行','9 行仍需确认含税口径','不计入完单送审'])assert.ok(text.includes(label),label)
for(const patch of [{start:'2026-11-01'},{state:'unavailable'},{matched:6},{tax_pending:0}]){
 const original=transit
 transit={...original,...patch}
 const page=render('data')
 assert.ok(page.includes('在途报价与本期快照未核齐')&&!page.includes('找到报价 15 行'))
 transit=original
}
finance={...result,supplier_catalog:{state:'ready',rows:72,eligible:70,zero_rows:2,covered:10,overlap:5,matched_skus:3,groups:result.supplier_groups}}
const withCatalog=render('data')
for(const label of ['货品价目 72 条','重叠 5 行','去重后共 12 行','含税参考 ¥5.10 / 套'])assert.ok(withCatalog.includes(label),label)
finance={state:'unavailable'}
const failed=render('data')
assert.ok(failed.includes('数量未知')&&!failed.includes('可新送审 0 行'))
finance={...result,supplier_quotes:null,supplier_quote_lines:null,supplier_quote_covered:null}
assert.ok(render('data').includes('供应商报价 尚未取得'))
finance={...result,quote_source:'web',quotes:2,customer_missing:5,no_offer:17,
 pending_receipts:{state:'ready',matched:17,matched_orders:13,direct:15,restored:2,conflicts:3,ambiguous:0,unmatched:2,
  headers:20,details:23,requires_costing:20,has_unit_price:false}}
const receipt=render('data')
assert.ok(receipt.includes('查客户与报价缺项')&&!text.includes('查客户与报价缺项'))
assert.ok(!calls.some(p=>p.startsWith('/api/local-receipt-review')))
for(const label of ['客户无对应报价 17 行','已关联 17 行，涉及 13 单','信息冲突 3 行','未成本核算 20 单','剩余结算金额不能用作供货价'])assert.ok(receipt.includes(label),label)
finance={...result,pending_receipts:{state:'invalid',matched:17}}
assert.ok(render('data').includes('采购待结算明细校验失败'))
assert.ok(!render('data').includes('已关联 17 行'))
finance={...result,coverage_end:'2026-12-20 23:59:59'}
assert.ok(render('data').includes('数量未知'))
calls=[]
rehearsal=true
render('data')
assert.ok(!calls.includes('/api/local-finance-evidence')&&!calls.includes('/api/local-transit-quotes'))
// A short SKU from the exception list must not pull another item's price
// merely because it occurs in the longer SKU or a contract number.
const prices=path.join(__dirname,'../src/CustomerPriceBook.jsx')
const book=new Module(prices,module)
book.filename=prices
book.paths=module.paths
const group={client:'C-A',unit:'件',name:'正确商品',sku:'007',sale:100,lines:1,warning:'计量待核'}
book.require=name=>{
 if(name==='./liveApi.js')return {useRead:()=>({data:{groups:[
  {...group,token:'long',sku:'0071',name:'其他商品',warning:''},
  {...group,token:'contract',sku:'7',evidence:'合同007',name:'其他合同',warning:''},
  {...group,token:'exact'}
 ]}})}
 if(name==='./ui.jsx')return {...mod.require(name),Drawer:({children})=>children,
  WorkspaceContext:React.createContext(null),Tag:({children})=>children}
 if(name.startsWith('./'))return {}
 return require(name)
}
book._compile(transformSync(fs.readFileSync(prices,'utf8'),{loader:'jsx',format:'cjs'}).code,prices)
const fromGap=renderToStaticMarkup(React.createElement(book.exports.Book,{initialQuery:'007',from:result.start,to:result.end}))
assert.ok(fromGap.includes('正确商品')&&fromGap.includes('计量待核'))
assert.ok(!fromGap.includes('其他商品')&&!fromGap.includes('其他合同'))
console.log('财务资料详情、未取得、日期变化及演练隔离通过')
