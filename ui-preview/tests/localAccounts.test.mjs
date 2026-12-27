import test from 'node:test'
import assert from 'node:assert/strict'
import {readFileSync} from 'node:fs'
import {createRequire} from 'node:module'
import {transformSync} from 'esbuild'
import {JSDOM} from 'jsdom'
import React,{act} from 'react'

// Transpile just this component in memory. No server, browser or live API.
const w=new JSDOM('<main></main>',{url:'https://example.invalid/',pretendToBeVisual:true}).window
for(const key of ['window','document','navigator','FormData','Event','HTMLElement']){
  Object.defineProperty(globalThis,key,{value:w[key],configurable:true})
}
globalThis.IS_REACT_ACT_ENVIRONMENT=true
const {createRoot}=await import('react-dom/client')
const require=createRequire(import.meta.url)
const src=readFileSync(new URL('../src/LocalAccounts.jsx',import.meta.url),'utf8')
const code=transformSync(src,{loader:'jsx',format:'cjs'}).code
const mod={exports:{}}
const h=React.createElement
const passthrough=({children})=>h('div',{},children)
let response={rows:[],total:0}
let ledger
const reads=[]
function useLocalBook(key){
  assert.equal(key,'accounts')
  const [rows,replace]=React.useState(ledger.rows)
  const [saving,busy]=React.useState(false)
  async function save(next){
    ledger.calls++
    busy(true)
    try{
      await ledger.delay
      if(ledger.fail)throw Error('写入失败')
      ledger.rows=next
      replace(next)
    }finally{busy(false)}
  }
  return {rows,save,saving,error:ledger.error,loading:ledger.loading}
}
const mock={
  './localBook.js':{useLocalBook},
  './DateRange.jsx':()=>h('span',{},'日期范围'),
  './localAccounts.css':{},
  './SalesPerformance.jsx':()=>h('p',{},'销售业绩'),
  './ui.jsx':{Drawer:passthrough,Button:({kind,...props})=>h('button',{type:'button',...props}),Tag:passthrough,
    money:n=>n==null?'—':(n/100).toFixed(2),number:String},
  './liveApi.js':{useRead:path=>{reads.push(path);return {data:typeof response==='function'?response(path):response}}}
}
new Function('module','exports','require',code)(mod,mod.exports,name=>mock[name]||require(name))
const {draftRecord,default:LocalAccounts}=mod.exports
const today='2026-12-24'
const input={kind:'income',day:today,amount:'20.4',party:'模拟企业',ref:'IN-001',category:'银行转账'}
const income=draftRecord(input,[],today,'A')
const claim={...input,kind:'receipt',sourceId:'A',amount:'18',order:'JKY1',category:'销售回款',ref:'RC-001'}

test('draft controls preserve cents, reject inconsistent allocations and duplicate references',()=>{
  assert.equal(income.amount,2040)
  const paid=draftRecord(claim,[income],today,'B')
  const list=[income,paid]
  for(const patch of [{amount:'2.41'},{amount:'2.401'},{amount:'0'},{day:'2026-12-22'},{party:'其他企业'},{sourceId:''}]){
    assert.throws(()=>draftRecord({...claim,ref:'RC-002',...patch},list,today,'C'))
  }
  assert.equal(draftRecord({...claim,ref:'RC-002',amount:'2.40'},list,today,'C').amount,240)
  assert.throws(()=>draftRecord(input,list,today,'A'))
  assert.throws(()=>draftRecord(input,list,today,'C'))
})

const data={session:{username:'fixture',today,localContext:'acceptance',role:'admin'}}
function mount(t,context=data){
  reads.length=0
  ledger={rows:[],calls:0}
  const root=createRoot(document.querySelector('main'))
  t.after(()=>act(async()=>root.unmount()))
  return feature=>act(async()=>root.render(h(LocalAccounts,{feature,data:context,go(){},openFeature(){}})))
}
const click=async label=>act(async()=>{
  const button=Array.from(document.querySelectorAll('button')).find(b=>b.textContent===label)
  assert.ok(button,label)
  button.click()
})
const fill=(name,value)=>{document.querySelector('input[name='+name+']').value=value}
const book=()=>ledger.rows

test('income entered once can be allocated into a partial receipt then traced in the journal',async t=>{
  const show=mount(t)
  await show('进款池')
  await click('新建进款单')
  for(const key of ['amount','party','ref'])fill(key,input[key])
  await click('保存草稿')
  assert.equal(book()[0].amount,2040)
  await click('认领收款')
  for(const key of ['amount','order','ref'])fill(key,claim[key])
  await click('保存草稿')
  assert.equal(book()[0].sourceId,book()[1].id)
  assert.match(document.body.textContent,/可分配 2.40/)
  await show('收款单')
  assert.match(document.body.textContent,/RC-001/)
  await show('往来流水')
  assert.match(document.body.textContent,/IN-001/)
})

test('all modules render source data or explicit missing states',async t=>{
  const show=mount(t)
  for(const feature of ['进款单','收款单','费用管理','业绩报表','进款池','往来流水','广告发票结算中心',
    '订单对账','应收报告','利润报表','财务结算']){
    response={state:'missing',summary:{},rows:[],total:0,counts:{all:0},groups:[],clients:[],brands:[],start:today,end:today,
      sources:Object.fromEntries(['sales','payable','customer_balance','supplier_balance','settlement'].map(k=>[k,{}]))}
    if(feature==='订单对账')response.rows=[{order_no:'JKY1',web_order_nos:['网店001'],settlement_nos:[],bill_nos:[],status:'missing',reason:'缺少结算'}]
    await show(feature)
    assert.ok(document.querySelector('main').textContent.trim(),feature)
    if(feature==='订单对账'){
      await click('核对明细')
      assert.match(document.body.textContent,/网店001/)
    }
  }
})

test('blocks writes on loading, invalid records or read error, without blocking independent order reports',async t=>{
  const show=mount(t)
  ledger.loading=true
  await show('进款单')
  assert.match(document.body.textContent,/正在读取/)
  assert.equal(document.querySelector('button'),null)
  ledger.loading=false
  ledger.error=Error()
  await show('进款单')
  assert.match(document.body.textContent,/暂停编辑/)
  assert.equal(document.querySelector('button'),null)
  ledger.error=null
  ledger.rows=[{}]
  await show('费用管理')
  assert.match(document.body.textContent,/暂停编辑/)
  assert.equal(ledger.calls,0)
  await show('业绩报表')
  assert.match(document.body.textContent,/销售业绩/)
})

test('waits for the local book before acknowledging a save, rejects double submission, preserves a failed draft',async t=>{
  const show=mount(t)
  await show('进款单')
  await click('新建进款单')
  for(const key of ['amount','party','ref'])fill(key,input[key])
  let finish
  ledger.delay=new Promise(resolve=>{finish=resolve})
  const submit=document.querySelector('button[type="submit"]')
  await act(async()=>{submit.click();submit.click()})
  assert.equal(ledger.calls,1)
  assert.equal(submit.disabled,true)
  assert.equal(book().length,0)
  ledger.fail=true
  await act(async()=>finish())
  assert.match(document.body.textContent,/写入失败/)
  assert.equal(book().length,0)
  assert.equal(document.querySelector('input[name=ref]').value,input.ref)
  ledger.fail=false
  await click('保存草稿')
  assert.equal(book().length,1)
  assert.match(document.body.textContent,/已保存至本机/)
  w.confirm=()=>true
  ledger.fail=true
  await click('撤销')
  assert.equal(book().length,1)
  ledger.fail=false
  await click('撤销')
  assert.equal(book().length,0)
})

function proofFixture(){
 const raw={order_no:'JK1',web_order_nos:['000038'],product:'面膜',lines:1,brand:'品牌甲',
  ordered_at:today+' 09:10:00',customer:'模拟客户',due_cents:7777,status:'missing',
  settlement_nos:[],bill_nos:[],reason:'缺结算'}
 response={rows:[raw],start:today,end:today,observed_at:today,offset:0,limit:10,total:1,
  sources:{sales:{origin:'local',total:0},settlement:{origin:'local',total:0},customer_balance:{sync_error:'validation'}},
  receiving:{completed:1,unknown:0,zero:0,positive:1,due_cents:7777,with_customer:1,linked:0,
   days:[{day:today,positive:1,due_cents:7777,linked:0}]}}
}

test('latest order activity explains older references outside filtered details',async t=>{
 const show=mount(t)
 proofFixture()
 response.receiving.last_order_day={day:'2026-12-25',total:32,completed:0}
 response.receiving.last_positive_day=today
 await show('往来流水')
 assert.match(document.body.textContent,/2026-12-25 下单 32 单，已完成 0 单/)
 assert.match(document.body.textContent,/最近一笔下单于 2026-12-24/)
 await click('查看当日')
 assert.doesNotMatch(document.body.textContent,/下单 32 单/)
 assert.equal(ledger.calls,0)
})

test('verified order reference is separate from booking and cannot invent date, reference or amount',async t=>{
 const show=mount(t)
 proofFixture()
 await show('进款池')
 assert.match(document.body.textContent,/JK1/)
 assert.match(document.body.textContent,/77.77/)
 assert.equal(ledger.calls,0)
 await click('凭流水登记')
 const val=name=>document.querySelector('input[name='+name+']').value
 assert.equal(val('party'),'模拟客户')
 assert.equal(val('order'),'JK1')
 assert.equal(val('brand'),'品牌甲')
 assert.equal(val('amount'),'')
 assert.equal(val('day'),'')
 assert.equal(val('ref'),'')
 assert.equal(ledger.calls,0)
 fill('amount','12.34');fill('day',today);fill('ref','BANK-A')
 await click('保存草稿')
 assert.equal(ledger.calls,1)
 assert.equal(book()[0].amount,1234)
 await click('认领收款')
 assert.equal(val('amount'),'12.34')
 assert.equal(val('order'),'JK1')
 assert.equal(val('ref'),'')
 assert.equal(ledger.calls,1)
})

test('empty settlement and journal keep order references outside the posted ledger',async t=>{
 const show=mount(t)
 proofFixture()
 response.total=0
 response.rows[0].order_nos=[]
 for(const page of ['进款单','收款单','往来流水','财务结算']){
  await show(page)
  assert.match(document.body.textContent,/原单应收参考/)
  if(page==='往来流水')await click('查看当日')
  assert.match(document.body.textContent,/000038/)
  assert.match(document.body.textContent,/订单应收不代表实际到账或欠款/)
  assert.equal(ledger.calls,0)
 }
})

const production={username:'finance-fixture',full_suite:true,today,role:'admin',historyAccess:true,desk_access:['/api/sales-desk','/api/collection-desk']}
test('production distinguishes missing order-level dues, opens all orders on demand and keeps history read-only',async t=>{
 const show=mount(t,{session:production})
 proofFixture()
 const historical=response
 const raw={...historical,rows:[{...historical.rows[0],order_no:'CUR1',due_cents:null,sale_cents:41000}]}
 const current={...raw,prepared_at:'2026-12-26 10:25:27',rows:[],total:0,receiving:{...raw.receiving,positive:0,unknown:1,due_cents:0,days:[]}}
 response=path=>path.includes('history=1')?historical:path.includes('receiving')?current:raw
 await show('进款池')
 assert.match(document.body.textContent,/1 单缺订单级应收金额/)
 assert.match(document.body.textContent,/近期快照 2026-12-24/)
 assert.match(document.body.textContent,/后台计算 2026-12-26 10:25:27/)
 assert.ok(reads.every(path=>path.includes('scope=receiving')&&!path.includes('history')))
 await click('查看全部状态原单')
 assert.match(document.body.textContent,/CUR1/)
 assert.doesNotMatch(document.querySelector(".la-source").textContent,/410\.00|凭流水登记|分配进款/)
 assert.ok(reads.some(path=>!path.includes('scope=receiving')))
 await click('查历史原单')
 assert.match(document.body.textContent,/历史原单只读/)
 assert.doesNotMatch(document.body.textContent,/后台计算/)
 assert.match(document.body.textContent,/77\.77/)
 assert.doesNotMatch(document.querySelector(".la-source").textContent,/CUR1|凭流水登记|分配进款/)
 assert.ok(reads.at(-1).includes('history=1'))
 await click('返回近期原单')
 assert.doesNotMatch(document.body.textContent,/77\.77|CUR1/)
 assert.equal(ledger.calls,0)
})

test('draft service failure permits separate read-only order lookup but never bypasses denial',async t=>{
 const show=mount(t,{session:{...production,historyAccess:false}})
 proofFixture()
 ledger.error=Error('unavailable')
 await show('进款单')
 assert.match(document.body.textContent,/暂停编辑/)
 assert.match(document.body.textContent,/JK1/)
 assert.doesNotMatch(document.body.textContent,/查历史原单|凭流水登记|新建进款单/)
 ledger.error=Object.assign(Error(),{status:403})
 reads.length=0
 await show('往来流水')
 assert.match(document.body.textContent,/无权读取/)
 assert.doesNotMatch(document.body.textContent,/JK1/)
 assert.equal(reads.length,0)
 assert.equal(ledger.calls,0)
})
