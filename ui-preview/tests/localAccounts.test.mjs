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
  './liveApi.js':{useRead:()=>({data:response})}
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
function mount(t){
  ledger={rows:[],calls:0}
  const root=createRoot(document.querySelector('main'))
  t.after(()=>act(async()=>root.unmount()))
  return feature=>act(async()=>root.render(h(LocalAccounts,{feature,data,go(){},openFeature(){}})))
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
