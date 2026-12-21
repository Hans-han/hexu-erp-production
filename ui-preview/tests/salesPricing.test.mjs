import test from 'node:test'
import assert from 'node:assert/strict'
import React from 'react'
import {renderToStaticMarkup} from 'react-dom/server'
import {build} from 'esbuild'
import {createRequire} from 'node:module'
import {fileURLToPath} from 'node:url'

const compiled=await build({entryPoints:[fileURLToPath(new URL('../src/SalesPricingRules.jsx',import.meta.url))],
  platform:'node',format:'cjs',bundle:true,write:false,external:['react','react-dom'],loader:{'.css':'empty'}})
const mod={exports:{}}
new Function('module','exports','require',compiled.outputFiles[0].text)(mod,mod.exports,createRequire(import.meta.url))
const {pricingPreview,LineChecks,SavedCheck}=mod.exports
const render=(view,props)=>renderToStaticMarkup(React.createElement(view,props))
const row={ordered_at:'2026-12-14 12:00:00',sku:'试样',qty:3,sale_cents:8000}
const p={client:'客户',platform:'平台',brand:'品牌',business_type:'代发',sku:row.sku,supply:'16.00',sale:'26.00',confirm_variance:false}
const contract={client:p.client,sku:p.sku,starts:'2026-12-14',ends:'2026-12-14',supply:1600,sale:2600,supply_ref:'采购协议',sale_ref:'销售协议'}
const base={client:p.client,freight:100,other:30,packing:20,basis:'line',note:'配送依据'}
const match={...base,business_type:p.business_type,basis:'unit'}
const data={contracts:[contract],cost_rules:[base,match]}

test('核价页同时显示上下游依据与完整行成本，核对的是原单销售额',()=>{
  const body=render(LineChecks,{row,p,data})
  for(const phrase of ['采购协议','销售协议','配送依据','78.00','80.00','2.00','3.00','0.60','0.90','对下合计与原单销售金额不符'])
    assert.ok(body.includes(phrase),phrase)
  assert.ok(render(LineChecks,{row,p:{...p,supply:'12'},data}).includes('供货价与合同不符'))
})
test('按下单日（含起止日）与业务条件选择规则，拒绝同级冲突',()=>{
  const result=pricingPreview(data,row,p)
  assert.equal(result.contract,contract)
  assert.deepEqual(result.costs,{freight:300,packing:60,other:90})
  assert.equal(pricingPreview(data,{...row,ordered_at:'2026-12-15'},p).missing,true)
  assert.equal(pricingPreview(data,row,{...p,business_type:''}).costs.freight,100)
  const conflict=pricingPreview({cost_rules:[match,{...base,brand:p.brand}]},row,p)
  assert.equal(conflict.conflict,true)
  assert.equal(conflict.costs,null)
})
test('历史订单缺合同没有已核标记，差异可追溯',()=>{
  assert.ok(render(SavedCheck,{line:{}}).includes('未核合同'))
  const check={contract,issues:['供货价与合同不符'],confirmed:true,reason:'优惠',actor:'经办人'}
  const body=render(SavedCheck,{line:{price_check:check},detail:true})
  for(const phrase of ['供货价与合同不符','差异已确认','经办人','优惠'])assert.ok(body.includes(phrase))
})
