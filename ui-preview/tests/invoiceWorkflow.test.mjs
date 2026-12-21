// Render the real drawers without a browser or an HTTP listener.
import test from 'node:test'
import assert from 'node:assert/strict'
import {build} from 'esbuild'
import {createRequire} from 'node:module'
import {fileURLToPath} from 'node:url'
import React from 'react'
import {renderToStaticMarkup} from 'react-dom/server'

const result=await build({
 stdin:{contents:`
   export {default as Request} from './InvoiceRequest.jsx'
   export {default as Sales} from './SalesDesk.jsx'
   export {default as Check} from './InvoiceCheck.jsx'
   export {pasteHandoff,handoffEntries} from './InvoicePool.jsx'
 `,resolveDir:fileURLToPath(new URL('../src/',import.meta.url))},
 platform:'node',format:'cjs',bundle:true,write:false,external:['react','react-dom'],loader:{'.css':'empty'},
 plugins:[{name:'offline',setup(b){
   b.onLoad({filter:/liveApi\.js$/},()=>({contents:`
    export function useRead(url){return {data:url?.includes('invoice_pool')?globalThis.pool:null,loading:!!url&&!url.includes('invoice_pool')}}
    export function post(){throw Error('Unexpected post')}
    export function api(){throw Error('Unexpected request')}
   `}))
 }}]
})
const mod={exports:{}},req=createRequire(import.meta.url)
new Function('module','exports','require','document','globalThis',result.outputFiles[0].text)(
 mod,mod.exports,s=>s==='react-dom'?{...req(s),createPortal:x=>x}:req(s),{body:{}},
 {pool:{month_issued:{count:1,total:15600,month:'2026-12',offset:0,rows:[{out_no:'OUT-001',client:'甲',day:'2026-12-02',lines:2,total:15600}]},rows:[],offset:0,total:0,limit:50,counts:Object.fromEntries(['all','pending','returned','ready','issued','handoff','blocked'].map(k=>[k,{count:0,total:0}]))}})
const {Request,Sales,Check}=mod.exports
test('批量交接按唯一商品行 ID 匹配并拦截重复流水、缺行和科学计数法',()=>{
 const {pasteHandoff,handoffEntries}=mod.exports
 const rows=['X','Y'].map(line_id=>({source:{order_no:'SAME',line_id},sku:'SAME'}))
 const refs=pasteHandoff(rows,'Y\t00017\nX\tref-81\n')
 assert.deepEqual(handoffEntries(rows,refs,' 底稿 '),[
   {line_id:'X',reference:'REF-81',evidence:'底稿',confirmed:true},
   {line_id:'Y',reference:'00017',evidence:'底稿',confirmed:true}
 ])
 for(const text of ['X\t12','X\t12\nX\t13','X\t12\nZ\t13','X\t12\nY\t'])assert.throws(()=>pasteHandoff(rows,text))
 for(const ref of ['','12E10','ref-81','x'.repeat(65)])assert.throws(()=>handoffEntries(rows,{...refs,Y:ref},'底稿'))
})
const render=(component,props)=>renderToStaticMarkup(React.createElement(component,props))
const title={id:1,title:'甲方',has_tax:true}
const item={client:'甲',line_id:'a',order_no:'SIM1',sku:'SKU1',name:'洗面奶',sale:2600,net:7500,qty:3,gross:7800,refund:300,status:'none',titles:[title]}
const pending={kind:'普票',title_id:1,title:title.title,note:'请核验',actor:'销售甲',day:'2026-12-10',status:'pending'}
test('销售只提交票种和已有抬头，批量同一客户共用一次选择',()=>{
 const html=render(Request,{items:[item,{...item,line_id:'b'}],version:1})
 assert.match(html,/提交财务审核/)
 assert.match(html,/150\.00/)
 assert.equal((html.match(/<select/g)||[]).length,1)
 assert.match(html,/selected=""/)
 assert.doesNotMatch(html,/进项票号|实票号码/)
})
test('销售已提交后不能重复申请，可查看退回理由重提',()=>{
 const html=render(Request,{items:[{...item,status:'pending',invoice_request:pending}],version:1})
 assert.doesNotMatch(html,/提交财务审核/)
 assert.match(html,/待财务审核/)
 const back=render(Request,{items:[{...item,status:'returned',invoice_request:{...pending,status:'returned',reason:'请复核抬头'}}]})
 assert.match(back,/请复核抬头/)
 assert.match(back,/提交财务审核/)
})
test('财务审核自动带入申请抬头，真实进项资料仍需核实',()=>{
 const row={goods_name:item.name,status:'9090',qty:3}
 const line={source:row,client:item.client,sku:item.sku,invoice_qty:3,invoice_request:pending,invoice_kind:'普票'}
 const html=render(Check,{row,data:{line,totals:{net:7500,refund:300,supply_total:4800},titles:[title],rights:{finance:true}},save:()=>{},value:()=>null})
 assert.match(html,/销售申请/)
 assert.match(html,/审核通过，加入待开票/)
 assert.match(html,/请核验/)
 assert.match(html,/<select disabled=/)
})
test('只有财务岗位可通过快捷入口进入开票池',()=>{
 const screen=role=>render(Sales,{initial:'pool',session:{desk_writes:['/api/sales-desk'],role,username:'employee4',today:'2026-12-18'}})
 assert.match(screen('finance'),/财务开票池筛选与处理/)
 assert.match(screen('admin'),/开票品名校对/)
 assert.doesNotMatch(screen('operations'),/财务开票池筛选与处理|开票品名校对/)
})

test('从销售单直达开票池五项汇总及当月票号明细',()=>{
 const session={desk_writes:['/api/sales-desk'],role:'finance',username:'employee4',today:'2026-12-18'}
 const html=render(Sales,{initial:'pool',stage:'month',session})
 const cards=html.match(/<nav class="io-cards".*?<\/nav>/s)[0]
 assert.equal((cards.match(/<button/g)||[]).length,5)
 for(const label of ['待审核','待开票','待回录','异常申请','本月已开票'])assert.ok(cards.includes(label))
 assert.match(cards,/156\.00/)
 assert.match(html,/OUT-001/)
 assert.match(html,/本月开票明细/)
})
