import assert from 'node:assert/strict'
import test from 'node:test'
import {build} from 'esbuild'
import {createRequire} from 'node:module'
import {fileURLToPath} from 'node:url'
import React from 'react'
import {renderToStaticMarkup} from 'react-dom/server'
import {canCheckStock,canCheckSales,groupLines,lineReceipts,stockBindings,stockIssuesCSV,stockMovements} from '../src/stockEvidence.js'
import {stockSummary} from '../src/stockSummary.js'

const binding={ownerId:'10000111111112222223',warehouseId:'20',skuId:'102',quantityId:'123',unitName:'盒'}
const row={...binding,ownerName:'甲',warehouseName:'一仓',goodsNo:'L1',skuBarcode:'0001',goodsName:'=演练',
  useQuantity:-2,currentQuantity:5,lockedQuantity:7}
const other={...row,warehouseId:'21',quantityId:'124',warehouseName:'二仓',currentQuantity:10,useQuantity:10}
const stock={kind:'inventory',end:'2026-12-21 09:00:00',observed_at:'2026-12-21 09:01:00',rows:[row,other]}
const item={sku:'0001',warehouse:'一仓',owner:'品牌',jackyun_binding:binding}
const group={code:'G1',items:[item]}
const session={role:'operations',username:'王',desk_access:['/api/sales-desk'],desk_writes:['/api/sales-desk']}
const sale={line_id:'L',order_no:'O',sku:'L1',qty:6,verified_return:2}
test('商品与销售权限分别校验，公共账号不开放追溯及导出',()=>{
  assert.ok(canCheckSales(session))
  assert.ok(canCheckStock({...session,modules:['trade']}))
  for(const change of [{modules:['trade']},{modules:['sales']},{username:'Preview'},{role:'viewer'},
     {role:'customer'},{desk_access:[]},{desk_writes:[]},{ad_scoped:true}]){
    assert.equal(canCheckSales({...session,...change}),false)
  }
  assert.equal(canCheckStock({...session,username:'preview'}),false)
})
test('库存追溯校验货主、分仓、规格、单位与库存标识，拒绝重复和混用绑定',()=>{
  const result=stockBindings(stock,row,[group])
  assert.equal(result.bound.length,1)
  const movement={owner:'品牌',warehouse:'一仓',sku:'0001',delta:-1}
  assert.deepEqual(stockMovements([movement,{...movement,owner:'另一家'},{...movement,warehouse:'二仓'},
    {...movement,sku:'001'}],result.keys),[movement])
  for(const k of Object.keys(binding)){
    const changed={...item,jackyun_binding:{...binding,[k]:'999'}}
    const response=stockBindings(stock,row,[{items:[changed]}])
    assert.equal(response.keys.size,0)
    assert.equal(response.bound.length,0)
  }
  const conflict=stockBindings(stock,row,[group,{items:[{...item,jackyun_binding:null}]}])
  assert.equal(conflict.keys.size,0)
  assert.ok(conflict.warning)
  assert.equal(stockBindings({...stock,rows:[row,row]},row,[group]).bound.length,0)
  assert.equal(stockBindings({rows:[row]},row,[group]).bound.length,0)
})
test('团次订单和实收凭证复核防止同团串仓、错单和过时核准数量',()=>{
  const lines={code:'G1',rows:[sale,{...sale,manual:true},{...sale,sku:'L11'}]}
  const selection={group,item}
  assert.deepEqual(groupLines(stock,row,selection,lines),{rows:[sale],omitted:2})
  assert.equal(groupLines(stock,row,selection,{...lines,code:'G2'}),null)
  const second={...item,sku:'102',warehouse:'二仓',jackyun_binding:other}
  assert.equal(groupLines(stock,row,{item,group:{...group,items:[item,second]}},lines).rows.length,0)
  const receipt={state:'approved',proposal:{qty:2,warehouse:'三仓'}}
  const details={line:{source:sale,sku:sale.sku,verified_return:2,group_match:{code:'G1',owner:'品牌',warehouse:'一仓'}},
    return_history:[receipt,{...receipt,state:'rejected'}]}
  assert.deepEqual(lineReceipts(selection,sale,details),[receipt])
  for(const change of [{line_id:'XX'},{order_no:'Y'},{verified_return:1}]){
    assert.equal(lineReceipts(selection,{...sale,...change},details),null)
  }
  assert.equal(lineReceipts(selection,sale,{...details,return_history:[]}),null)
})
test('按当前筛选跨页导出，保留长编号和负数，排除正常分仓，净额为正仍可追溯',()=>{
  const rows=[row,other,...Array.from({length:42},(_,i)=>({...row,skuId:String(200+i),quantityId:String(501+i),
    goodsNo:'N'+i,currentQuantity:'-0.01',lockedQuantity:null,useQuantity:0}))]
  const csv=stockIssuesCSV(stockSummary(rows,10,'negative').scoped.groups,stock)
  assert.equal(csv.split('\r\n').length,44)
  assert.match(csv,/锁定超过现存/)
  assert.match(csv,/现存为负/)
  assert.match(csv,/'10000111111112222223/)
  assert.match(csv,/'0001/)
  assert.match(csv,/'=演练/)
  assert.match(csv,/,5,7,-2,/)
  assert.match(csv,/N41/)
  assert.doesNotMatch(csv,/二仓/)
  assert.equal(stockIssuesCSV(stockSummary(rows,10,'positive').scoped.groups,stock).split('\r\n').length,2)
})
test('实页首屏渲染显示按需追溯入口，销售模块关闭时不渲染',async()=>{
  const bundle=await build({entryPoints:[fileURLToPath(new URL('../src/StockEvidence.jsx',import.meta.url))],
    platform:'node',format:'cjs',bundle:true,write:false,external:['react','react-dom'],loader:{'.css':'empty'}})
  const mod={exports:{}}
  new Function('module','exports','require',bundle.outputFiles[0].text)(mod,mod.exports,createRequire(import.meta.url))
  const html=opts=>renderToStaticMarkup(React.createElement(mod.exports.default,{row,report:stock,session:opts}))
  assert.match(html(session),/查销售、退回和库存流水/)
  assert.equal(html({...session,modules:['trade']}),'')
})
