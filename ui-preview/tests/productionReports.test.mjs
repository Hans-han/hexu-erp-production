import test from 'node:test'
import assert from 'node:assert/strict'
import {readFileSync} from 'node:fs'
import {transformSync} from 'esbuild'
import {JSDOM} from 'jsdom'
import React,{act,createElement as h} from 'react'
import * as values from '../src/localStatsValues.js'
import * as modules from '../src/moduleAccess.js'
import * as trade from '../src/liveTrade.js'

const w=new JSDOM('<main></main>',{url:'https://example.invalid/'}).window
for(const k of ['window','document','navigator','Event','HTMLElement'])Object.defineProperty(globalThis,k,{value:w[k],configurable:true})
globalThis.IS_REACT_ACT_ENVIRONMENT=true
const {createRoot}=await import('react-dom/client')
const noChart=()=>null
let reads,links
const period={first:'2026-12-20',last:'2026-12-24',source:'2026-12-24 19:01:22'}
function useRead(path){
 if(!path)return {}
 reads.push(path)
 if(path.includes('view=attribution'))return {data:{...period,total:{orders:0,lines:0,sale_cents:null,profit_lines:0},rows:[]}}
 if(path.includes('view=cash'))return {data:{ledger:true,rows:[],sources:{},spend:[]}}
 if(path.includes('view=evidence'))return {data:{}}
 if(path.includes('by=status')){
  const row={label:'待审核',orders:3,qty:3,lines:3,sale:1200,priced:0,gift:0,missing:0}
  return {data:{...period,total:row,rows:[row],days:[],undated:{lines:0},cancelled:0}}
 }
 throw Error(path)
}
const mocks={react:React,
 './liveApi.js':{useRead},
 './ui.jsx':{Button:({kind,...props})=>h('button',{type:'button',...props}),money:String,number:String},
 './localBook.js':{useLocalBook:()=>({rows:[]})},
 './localStatsValues.js':values,
 './liveFinance.js':{},'./liveTrade.js':{},'./localStats.css':{},
 './DateRange.jsx':noChart,'./ReportGrid.jsx':noChart,'./SmartSelect.jsx':noChart,
 './SalesOwnerReview.jsx':noChart,'./SalesAttributionCharts.jsx':noChart
}
const Component=readComponent('LocalStats',useRead).default
function mount(t){
 reads=[];links=[]
 const root=createRoot(document.querySelector('main'))
 t.after(()=>act(async()=>root.unmount()))
 return (feature,patch={})=>act(async()=>root.render(h(Component,{feature,
  data:{session:{full_suite:true,role:'admin',username:'fixture',historyAccess:true,desk_access:['/api/sales-desk','/api/collection-desk'],...patch}},
  openFeature:link=>links.push(link),go:link=>links.push(link)})))
}
const click=label=>act(async()=>document.querySelector('main')&&[...document.querySelectorAll('button')].find(b=>b.textContent===label).click())

test('production shows source timestamp and drills into order status within current archive',async t=>{
 const show=mount(t)
 await show('销售仪盘表')
 assert.match(document.body.textContent,/2026-12-24 19:01/)
 await click('查历史统计')
 await click('按状态查销售单')
 assert.match(reads.at(-1),/history=1.*by=status/)
 assert.match(document.body.textContent,/待审核/)
 assert.equal(document.querySelector('[aria-label=查看方式]').value,'overview')
})

test('empty cash report opens the incoming source without counting drafts as payments',async t=>{
 const show=mount(t)
 await show('资金报表')
 assert.match(document.body.textContent,/进款草稿和吉客云订单金额不计入/)
 await click('核对进款原单')
 assert.deepEqual(links,['进款池'])
})

test('no report requests for restricted roles',async t=>{
 const show=mount(t)
 for(const patch of [{role:'sales'},{role:'viewer'},{ai_reader:true},{modules:['ads']},{ad_scoped:true}]){
  await show('销售仪盘表',patch)
  assert.match(document.body.textContent,/仅限/)
 }
 assert.deepEqual(reads,[])
})

function readComponent(file,read){
 const src=readFileSync(new URL('../src/'+file+'.jsx',import.meta.url),'utf8')
 const deps={...mocks,'./moduleAccess.js':modules,'./liveTrade.js':trade,
  './ui.jsx':{...mocks['./ui.jsx'],Tabs:noChart,DayPick:noChart,Tag:noChart},
  './SalesMaintenance.jsx':{ClientFilter:noChart},
  '@tabler/icons-react':{IconTruck:noChart},
  './liveApi.js':{useRead:read}}
 const mod={exports:{}}
 new Function('module','exports','require',transformSync(src,{loader:'jsx',format:'cjs'}).code)(mod,mod.exports,k=>deps[k]||{})
 return mod.exports
}

const snapshot={state:'ready',rows:[],total:0,observed_at:'2026-12-27 08:11:10',start:period.first,end:period.last}
const admin={role:'admin',username:'fixture',full_suite:true,today:'2026-12-27',desk_access:['/api/sales-desk']}
test('logistics shows distinct snapshot and preparation timestamps only when present',async t=>{
 const prepared={...snapshot,warehouses:[],logistics_counts:{},audit_counts:{},prepared_at:'2026-12-27 08:16:20'}
 const recent={...prepared,prepared_at:undefined}
 const Wms=readComponent('LocalWms',(path,{validate})=>({data:validate(path.includes('history=1')?prepared:recent)})).default
 const root=createRoot(document.querySelector('main'))
 t.after(()=>act(async()=>root.unmount()))
 await act(async()=>root.render(h(Wms,{session:{...admin,historyAccess:true},memory:{}})))
 assert.doesNotMatch(document.body.textContent,/后台计算/)
 await click('查历史物流')
 assert.match(document.body.textContent,/数据同步 2026-12-27 08:11/)
 assert.match(document.body.textContent,/后台计算 2026-12-27 08:16:20/)
})

test('empty distribution orders explain sales scope without showing admin-only history',async t=>{
 const response={...snapshot,order_count:0,audit:'all',limit:50,offset:0,next_offset:null,until:admin.today}
 const {LiveTrade}=readComponent('LiveTrade',path=>({data:path.includes('sales-desk')?{snapshot:response}:response}))
 const root=createRoot(document.querySelector('main'))
 t.after(()=>act(async()=>root.unmount()))
 const render=session=>act(async()=>root.render(h(LiveTrade,{session,day:admin.today,route:{view:'orders'},memory:{}})))
 await render({...admin,role:'sales',modules:['sales']})
 assert.match(document.body.textContent,/共享订单池权限/)
 assert.doesNotMatch(document.body.textContent,/按单号查历史/)
 await render(admin)
 assert.match(document.body.textContent,/按单号查历史/)
 assert.match(document.body.textContent,/下单截至 2026-12-27/)
})
