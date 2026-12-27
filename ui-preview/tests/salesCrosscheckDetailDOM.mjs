// Synthetic order price outcomes; no HTTP session or customer data required.
import assert from 'node:assert/strict'
import {createRequire} from 'node:module'
import {setTimeout as wait} from 'node:timers/promises'
import {fileURLToPath} from 'node:url'
import {build} from 'esbuild'
import React from 'react'

const require=createRequire(import.meta.url)
const {JSDOM}=require('jsdom')
const {window:w}=new JSDOM('<main></main>',{url:'https://example.invalid/',pretendToBeVisual:true})
for(const name of ['window','document','navigator','CustomEvent','Event','HTMLElement','FormData']){
  Object.defineProperty(globalThis,name,{value:w[name],configurable:true})
}
const code=await build({
  stdin:{contents:"export {default as SalesCatalog} from './SalesCatalog.jsx';export {bindSession} from './liveApi.js';export {WorkspaceContext} from './ui.jsx'",
    resolveDir:fileURLToPath(new URL('../src/',import.meta.url))},
  platform:'node',format:'cjs',bundle:true,write:false,external:['react','react-dom'],loader:{'.css':'empty'}
})
const mod={exports:{}}
new Function('module','exports','require',code.outputFiles[0].text)(mod,mod.exports,require)
const {SalesCatalog,bindSession,WorkspaceContext}=mod.exports
const {createRoot}=await import('react-dom/client')
const root=createRoot(document.querySelector('main'))
const common={brand:'样例品牌',sku:'DEMO',ordered_at:'2026-12-22',order_no:'JCK-DEMO',price_unit:'盒',source_sale_unit_cents:1900,
 local_sale_unit_cents:2200,quote:12,quote_cents:1200,quote_unit:'瓶',memo:'',comparison:'两边价差',state:'价差',quote_source:'吉客云 API 报价快照'}
const rows=[
 {...common,line_id:'line-1',signature:'sig-1',goods_name:'样例一'},
 {...common,line_id:'line-2',signature:'sig-2',goods_name:'样例二',local_sale_unit_cents:null,comparison:'缺一方价格'},
 {...common,line_id:'line-3',signature:'sig-3',goods_name:'样例三',local_sale_unit_cents:1900,comparison:'两边同价',batch_eligible:true},
 {...common,line_id:'line-4',signature:'sig-4',brand:'其他品牌',goods_name:'样例四',local_sale_unit_cents:null,comparison:'原单已变，需重新核价'},
 {...common,line_id:'line-5',signature:'sig-5',goods_name:'样例五',local_sale_unit_cents:1900,comparison:'两边同价',batch_eligible:true,order_no:'JCK-2'},
 {...common,line_id:'line-6',signature:'sig-6',brand:'其他品牌',goods_name:'已关账样例',local_sale_unit_cents:1900,comparison:'两边同价',price_confirmed:true,invoice_block_reason:'原单所属期间已关账，不能登记开票需求'},
]
const calls=[]
const confirmed=new Set(['line-6'])
const recorded=new Map()
let orderPool
globalThis.fetch=async(url,opts)=>{
 const params=new URL(url,'https://example.invalid').searchParams
 const brand=params.get('brand'),filter=params.get('filter')
 if(opts.method==='POST'){
  const req=JSON.parse(opts.body)
  calls.push(req)
  if(req.operation==='batch_confirm')req.entries.forEach(item=>confirmed.add(item.line_id))
  if(req.operation==='invoice_decision')req.entries.forEach(item=>recorded.set(item.line_id,
   req.decisions?.[item.line_id]??(req.need_invoice?req.invoice_kind:'无需开票')))
  return Response.json({ok:true,count:req.entries.length,invoice_line_ids:req.entries.map(item=>item.line_id)})
 }
 const filtered=rows.filter(row=>!brand||row.brand===brand).map(row=>({...row,
  batch_eligible:row.batch_eligible&&!confirmed.has(row.line_id),
  invoice_eligible:confirmed.has(row.line_id)&&!recorded.has(row.line_id)&&!row.invoice_block_reason,
  invoice_decision:recorded.get(row.line_id)||null,
  price_review:confirmed.has(row.line_id)?{operation:'confirm'}:null}))
 const group=row=>row.batch_eligible?'可确认':confirmed.has(row.line_id)&&!row.invoice_eligible?'已处理':'待处理'
 const counts=Object.fromEntries(['待处理','可确认','已处理'].map(key=>[key,filtered.filter(r=>group(r)===key).length]))
 const chosen=filter in counts?filtered.filter(r=>group(r)===filter):filtered
 return Response.json({order_pool:orderPool,rows:chosen,total:chosen.length,counts:{...counts,全部:filtered.length},
  brands:[{name:'样例品牌',orders:2,lines:4},{name:'其他品牌',orders:1,lines:2}]})
}
const select=(el,value)=>{el.value=value;el.dispatchEvent(new Event('change',{bubbles:true}))}
const button=(label,scope=document)=>[...scope.querySelectorAll('button')].find(b=>b.textContent===label)
const aside=()=>document.querySelector('.sc-check-detail')
const cards=()=>document.querySelectorAll('.sc-price-card .sc-item')
async function until(check){
 for(let i=0;i<100;i++){if(check())return;await wait(20)}
 assert.fail('未出现预期界面')
}
try{
 bindSession('fixture')
 const app=React.createElement(SalesCatalog,{session:{role:'admin',desk_writes:['/api/sales-desk']},page:'sales_check'})
 root.render(React.createElement(WorkspaceContext.Provider,{value:{guard:{current:null}}},app))
 await until(()=>cards().length===3)
 const stateTabs=document.querySelector('[aria-label="处理进度"]')
 assert.equal(stateTabs.querySelector('[aria-pressed=true]').textContent,'待处理 3')
 assert.equal(stateTabs.textContent.replace(/\s+/g,' '),'待处理 3可确认 2已处理 1')
 assert.equal(document.querySelector('.sc-batch'),null)
 select(document.querySelector('[aria-label="详细筛选"]'),'全部')
 await until(()=>cards().length===6)
 assert.equal(button('编辑价格'),undefined)
 cards()[0].click()
 await until(()=>aside())
 const values=[...aside().querySelectorAll('.sc-overview-values div')].map(el=>el.textContent)
 assert.deepEqual(values,['吉客云原单价¥19.00 / 盒','ERP 销售单价¥22.00 / 盒','客户专属报价¥12.00 / 瓶'])
 assert.match(aside().textContent,/ERP 高于原单 ¥3.00/)
 assert.match(aside().textContent,/客户报价低于原单 ¥7.00/)
 assert.match(aside().textContent,/吉客云 API 报价快照/)
 button('编辑价格',aside()).click()
 await until(()=>aside().querySelector('.sc-tile-edit input'))
 assert.equal(aside().querySelector('.sc-tile-edit input').value,'19.00')
 cards()[1].click()
 await until(()=>aside().textContent.includes('缺 ERP 销售单价'))
 assert.equal(aside().querySelector('.sc-tile-edit'),null)
 assert.match(aside().textContent,/暂不计算价差/)
 assert.doesNotMatch(aside().textContent,/¥0.00|高于原单/)
 cards()[2].click()
 await until(()=>button('确认同价',aside()))
 assert.equal(button('编辑价格',aside()),undefined)
 cards()[3].click()
 await until(()=>aside().textContent.includes('原单已变，需重新核价'))
 assert.equal(button('确认同价',aside()),undefined)
 assert.equal(aside().querySelector('.sc-overview .sc-tile-edit'),null)
 cards()[5].click()
 await until(()=>aside()?.textContent.includes('已关账，不能登记开票需求'))
 assert.equal(button('登记是否开票',aside()),undefined)
 assert.equal(button('确认同价',aside()),undefined)
 const brand=document.querySelector('[aria-label="品牌筛选"]')
 assert.match(brand.textContent,/样例品牌（2 单 \/ 4 行）/)
 select(brand,'样例品牌')
 await until(()=>cards().length===4)
 document.querySelector('[aria-label="全选本页可确认明细"]').click()
 await until(()=>button('批量确认同价')&&!button('批量确认同价').disabled)
 assert.match(document.querySelector('.sc-batch').textContent,/已选 2 行/)
 assert.match(document.querySelector('.sc-list-summary').textContent,/筛选结果 4 行；本页可确认 2 行/)
 cards()[2].click()
 await until(()=>aside())
 button('返回列表',aside()).click()
 await until(()=>!aside())
 assert.equal(document.querySelector('[aria-label="品牌筛选"]').value,'样例品牌')
 assert.match(document.querySelector('.sc-batch').textContent,/已选 2 行/)
 button('批量确认同价').click()
 await until(()=>document.querySelector('.sc-invoice-prompt'))
 assert.deepEqual(calls[0].entries,[{line_id:'line-3',signature:'sig-3'},{line_id:'line-5',signature:'sig-5'}])
 const choices=document.querySelectorAll('.sc-invoice-entries select')
 assert.equal(choices.length,2)
 assert.ok(button('保存开票选择').disabled)
 select(choices[0],'专票')
 select(choices[1],'无需开票')
 await until(()=>!button('保存开票选择').disabled)
 button('保存开票选择').click()
 await until(()=>calls.length===2&&!document.querySelector('.sc-invoice-prompt'))
 assert.equal(calls[1].operation,'invoice_decision')
 assert.deepEqual(calls[1].entries,calls[0].entries)
 assert.deepEqual(calls[1].decisions,{'line-3':'专票','line-5':'无需开票'})
 assert.equal(calls[1].need_invoice,undefined)
 assert.equal(calls[1].invoice_kind,undefined)
 assert.match(document.querySelector('[role=status]').textContent,/已登记 2 条开票选择，未开票/)
 const linked=React.createElement(SalesCatalog,{key:'deep-link',session:{role:'admin',desk_writes:['/api/sales-desk']},
  page:'sales_check',initialQuery:'JCK-DEMO',initialLine:'line-6'})
 root.render(React.createElement(WorkspaceContext.Provider,{value:{guard:{current:null}}},linked))
 await until(()=>aside()?.textContent.includes('已关账样例'))
 assert.equal(document.querySelector('[aria-label="详细筛选"]').value,'全部')
 for (const pooled of [true,false]){
  orderPool=pooled
  const sales=React.createElement(SalesCatalog,{key:'sales-'+pooled,session:{role:'sales',desk_writes:['/api/sales-desk']},page:'crosscheck'})
  root.render(React.createElement(WorkspaceContext.Provider,{value:{guard:{current:null}}},sales))
  await until(()=>document.body.textContent.includes((pooled?'共享订单池':'本人订单')+' · 校对意见'))
  assert.equal(document.body.textContent.includes((pooled?'本人订单':'共享订单池')+' · 校对意见'),false)
 }
 console.log('销售共享池与本人订单范围标签通过')
 console.log('默认进度分组、详细筛选、返回保留筛选和选择、深链接通过')
 console.log('精确品牌、只选可确认明细、同价批量确认和一次登记混合开票需求通过')
 console.log('三种价格、两类价差、缺价/同价/原单已变、换单草稿状态均通过')
}finally{root.unmount();w.close()}
