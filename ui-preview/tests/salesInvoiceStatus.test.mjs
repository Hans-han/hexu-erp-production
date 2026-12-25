// Server-render the actual order cells and the two drawers using test rows only.
import test from 'node:test'
import assert from 'node:assert/strict'
import {build} from 'esbuild'
import {createRequire} from 'node:module'
import {fileURLToPath} from 'node:url'
import React from 'react'
import {renderToStaticMarkup} from 'react-dom/server'

const code=await build({
  stdin:{contents:"export * from './SalesInvoiceStatus.jsx';export {default as Request} from './InvoiceRequest.jsx'",
    resolveDir:fileURLToPath(new URL('../src/',import.meta.url))},
  platform:'node',format:'cjs',bundle:true,write:false,external:['react','react-dom'],loader:{'.css':'empty'}
})
const mod={exports:{}},require=createRequire(import.meta.url)
new Function('module','exports','require','document',code.outputFiles[0].text)(
  mod,mod.exports,s=>s==='react-dom'?{...require(s),createPortal:x=>x}:require(s),{body:{}})
const {orderInvoiceEntry,StatusCells,NameComparison,matchesInvoiceFilter,Request}=mod.exports
const render=(component,props)=>renderToStaticMarkup(React.createElement(component,props))
const source={line_id:'row',order_no:'SO3',sku:'CH-030',goods_name:'山茶花保湿精华液',status:'9090'}
const base={...source,client:'样例',sale:2600,net:7800,qty:3,refund:0,gross:7800,
  titles:[{id:1,title:'示例公司',has_tax:true}],invoice_need:'pending',status:'none'}
const entry=changes=>orderInvoiceEntry(source,{...base,...changes})
const cells=e=>render(StatusCells,{entry:e,finance:true,action:'申请开票'})

test('待核价行可直接设置无需开票，不纳入开票申请和异常申请',()=>{
  const row=orderInvoiceEntry(source,{line_id:'row',status:'unpriced',invoice_need:'none'})
  assert.equal(row.stage,'exempt')
  assert.equal(row.eligible,false)
  assert.ok(matchesInvoiceFilter(row,'下游需求-无需开票'))
  const html=cells(row)
  assert.match(html,/待核价/)
  assert.match(html,/先录进项/)
  assert.doesNotMatch(html,/登记进项/)
  assert.match(html,/<select id="ow-need-row" aria-label="下游开票需求 SO3 CH-030" title=/)
  assert.match(html,/value="none" selected=""/)
  assert.doesNotMatch(html,/申请开票/)
})

test('已核价的零售行仍能登记上游进项，未申请与无需开票有区别',()=>{
  const row=entry({invoice_need:'none',hold:'本行无需开票，请先调整开票需求'})
  assert.equal(row.stage,'exempt')
  assert.ok(matchesInvoiceFilter(row,'上游进项票-待收票'))
  assert.match(cells(row),/登记进项/)
  assert.doesNotMatch(cells(row),/申请开票|需核对/)
  assert.equal(entry({}).stage,'none')
  assert.ok(entry({}).eligible)
  assert.doesNotMatch(render(Request,{items:[row.item]}),/提交财务审核/)
})

test('原单与四方品名并列显示，非财务只显示核对结果，映射预填不代表已收票',()=>{
  const row=entry({name_map:{incoming:'护肤品·精华液',product:{name:'山茶精华',spec:'30ml'},
    ledger:'精华液30毫升',outgoing:'保湿精华液'}, name_status:'异名已审核'})
  assert.ok(matchesInvoiceFilter(row,'品名核对-异名已审核'))
  const compare=finance=>render(NameComparison,{entry:row,finance})
  for(const name of ['山茶花保湿精华液','护肤品·精华液','山茶精华 · 30ml','精华液30毫升','保湿精华液','待收票'])
    assert.ok(compare(true).includes(name),name)
  assert.doesNotMatch(compare(false),/护肤品·精华液|30ml|四方品名|登记进项/)
  assert.match(cells(row),/异名已审核/)
  const actual=entry({name_status:'品名不一致',incoming_status:'已收票',incoming_name:'鲜花精华'})
  assert.match(cells(actual),/品名不一致/)
  assert.match(cells(actual),/查看进项/)
  assert.match(render(NameComparison,{entry:actual,finance:true}),/鲜花精华/)
})

test('普票与专票需求分开申请，已提交或关账时锁定需求',()=>{
  const normal=entry({invoice_need:'normal'})
  const special=entry({invoice_need:'special',line_id:'row2'})
  const form=render(Request,{items:[normal.item,special.item]})
  assert.equal((form.match(/class="ir-group"/g)||[]).length,2)
  for(const kind of ['专票','普票']) assert.match(form,new RegExp('checked="" value="'+kind+'"'))
  assert.match(cells(entry({need_lock:'已关账'})),/<select [^>]+disabled="" title="已关账"/)
  assert.match(cells(entry({status:'pending'})),/<select [^>]+disabled=""/)
  assert.equal(entry({status:'pending'}).eligible,false)
  assert.equal(entry({status:'returned'}).eligible,true)
})

test('未核价时能先选需求，锁定的原单直接显示原因',()=>{
  const unpriced={status:'unpriced',invoice_need:'normal'}
  const open=cells(entry(unpriced))
  assert.match(open,/已记录需求/)
  assert.match(open,/先录进项/)
  const draft=entry({...unpriced,incoming_status:'进项草稿'})
  assert.match(cells(draft),/查看草稿/)
  assert.ok(matchesInvoiceFilter(draft,'上游进项票-进项草稿'))
  assert.equal(draft.eligible,false)
  assert.doesNotMatch(open,/申请开票|登记进项/)
  const held=cells(entry({...unpriced,need_lock:'原单已取消'}))
  assert.match(held,/>原单已取消</)
  assert.doesNotMatch(held,/先录进项|登记进项/)
  assert.match(held,/暂不可申请/)
})

test('按开票需求、票据状态和实收余额推荐当前行的下一步',()=>{
 const {orderStep}=mod.exports
 const next=changes=>orderStep(entry(changes),true)
 assert.deepEqual(next({}),['确认开票需求','need'])
 assert.deepEqual(next({invoice_need:'special',titles:[{id:1,has_tax:false}]}),['补充税号','invoice'])
 assert.equal(entry({invoice_need:'special',titles:[{id:1,has_tax:false}]}).eligible,false)
 assert.deepEqual(next({status:'pending'}),['审核申请','invoice'])
 assert.deepEqual(next({status:'ready'}),['登记交接','invoice'])
 assert.deepEqual(next({status:'handoff'}),['回录实票','invoice'])
 assert.deepEqual(next({invoice_need:'none',payment:{can_confirm:true}}),['确认应收','receivable'])
 assert.deepEqual(next({status:'issued',payment:{bill:'a',balance:800}}),['认领催款','collect'])
 assert.deepEqual(next({status:'issued',payment:{bill:'a',balance:0}}),['查看收款','collect'])
 assert.deepEqual(next({status:'issued',payment:{bill:'a',excess:1}}),['核对应收','receivable'])
})
