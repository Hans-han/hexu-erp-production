// Run with jsdom 26 in NODE_PATH. Bundle the current source in memory, all API reads use fixtures.
import assert from 'node:assert/strict'
import {createRequire} from 'node:module'
import {setTimeout as wait} from 'node:timers/promises'
import {fileURLToPath} from 'node:url'
import {build} from 'esbuild'
import React from 'react'

const require=createRequire(import.meta.url)
const {JSDOM}=require('jsdom')
const {window:w}=new JSDOM('<main></main><section id="ledger"></section>',{url:'https://example.invalid/',pretendToBeVisual:true})
for(const name of ['window','document','navigator','CustomEvent','Event','HTMLElement']){
  Object.defineProperty(globalThis,name,{value:w[name],configurable:true})
}
const scrolled=[]
w.HTMLElement.prototype.scrollIntoView=function(){scrolled.push(this)}
const code=await build({
  stdin:{contents:"export {LiveTrade} from './LiveTrade.jsx';export {bindSession} from './liveApi.js';export {mountOrderReader} from '../../static/order-reader.js'",
    resolveDir:fileURLToPath(new URL('../src/',import.meta.url))},
  platform:'node',format:'cjs',bundle:true,write:false,external:['react','react-dom'],loader:{'.css':'empty'}
})
const mod={exports:{}}
new Function('module','exports','require',code.outputFiles[0].text)(mod,mod.exports,require)
const {LiveTrade,bindSession,mountOrderReader}=mod.exports
const {createRoot}=await import('react-dom/client')
const root=createRoot(document.querySelector('main'))
const today='2026-12-24', keyword='商品A', path='/api/sales-desk'
const rows=Array.from({length:103},(_,i)=>({
  line_id:String(i),order_no:'JK-'+i,goods_name:keyword,sku:'SKU'+i,qty:1,ordered_at:today+' 08:00:00',status:'9090'
}))
const calls=[]
let total=rows.length
function read(url){
  const {pathname,searchParams:params}=new URL(url,w.location)
  if(params.get('view')==='invoice_meta')return {items:[],version:1}
  const offset=Number(params.get('offset')),limit=50,until=params.get('until')
  const snapshot={source:'jackyun',state:'ready',start:today,end:today,observed_at:today,until,offset,limit,
    rows:rows.slice(offset,Math.min(total,offset+limit)),total,order_count:total,
    next_offset:offset+limit<total?offset+limit:null}
  calls.push([pathname,params.get('q'),until,offset])
  return pathname===path?{snapshot}:snapshot
}
globalThis.fetch=async(url,opts)=>{
  assert.equal(opts.method,'GET')
  return Response.json(read(url))
}
const q=selector=>document.querySelector(selector)
async function until(check,label){
  for(let i=0;i<120;i++){
    if(check())return
    await wait(20)
  }
  assert.fail('未出现 '+label)
}
const button=(nav,label)=>[...nav.querySelectorAll('button')].find(b=>b.textContent===label)
async function page(n){
  const order='JK-'+(n-1)*50
  await until(()=>q('.sales-list tbody tr')?.textContent.includes(order),order)
  const table=q('.sales-list .table-wrap')
  const top=q('.sales-count'), bottom=table.nextElementSibling
  assert.ok(bottom&&button(bottom,'下一页'),'表格下方应有下一页按钮')
  for(const bar of [top,bottom]){
    assert.equal(button(bar,'下一页').disabled,n===3)
    assert.equal(button(bar,'上一页').disabled,n===1)
    assert.ok(bar.textContent.includes('第 '+n+' / 3 页'))
  }
  return bottom
}
try{
  bindSession('fixture-only')
  for(const role of ['viewer','admin','operations']){
    total=rows.length
    calls.length=0
    scrolled.length=0
    const access=role==='viewer'?[]:[path]
    const session={role,today,agent_feed:role==='viewer',desk_access:access,desk_writes:access}
    root.render(React.createElement(LiveTrade,{key:role,route:{view:'orders',q:keyword},day:today,session}))
    await until(()=>calls.length,'首次读取')
    const first=await page(1)
    assert.equal(scrolled.length,0)
    button(first,'下一页').click()
    const second=await page(2)
    assert.equal(scrolled.at(-1),q('.sales-count'))
    assert.equal(document.activeElement,q('.sales-count'))
    button(second,'下一页').click()
    const last=await page(3)
    assert.equal(document.querySelectorAll('.sales-list tbody tr').length,3)
    button(last,'上一页').click()
    button(await page(2),'首页').click()
    await page(1)
    assert.deepEqual(calls,[0,50,100,50,0].map(i=>[role==='operations'?path:'/api/trade/orders',keyword,today,i]))
    // The last page can disappear while the user is looking at a prior snapshot.
    total=2
    button(q('.sales-count'),'下一页').click()
    await until(()=>q('.sales-list tbody')?.children.length===2,'自动回到新的末页')
    assert.equal(calls.at(-1)[3],0)
    assert.equal(button(q('.sales-list'),'下一页'),undefined)
    console.log('通过 · '+role+' 订单明细上下翻页、保留搜索和截止日、定位和页数缩减')
  }
  total=rows.length
  await mountOrderReader({root:q('#ledger'),role:'admin',api:read,esc:String,money:String})
  const bottom=q('[data-lines] .table-wrap').nextElementSibling
  assert.ok(bottom&&button(bottom,'下一页'),'旧版订单明细底部应可翻页')
  button(bottom,'下一页').click()
  await until(()=>q('[data-lines] tbody tr')?.textContent.includes('JK-50'),'旧版第 2 页')
  assert.equal(document.activeElement,q('[data-lines]'))
  console.log('通过 · 旧版吉客云订单明细底部翻页')
}finally{
  root.unmount()
  w.close()
}
