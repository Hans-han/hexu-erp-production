// Optional source-level run with Node 22.15+ and jsdom 26 in NODE_PATH.
import assert from 'node:assert/strict'
import {createRequire,registerHooks} from 'node:module'
import {readFileSync} from 'node:fs'
import {transformSync} from 'esbuild'
import React,{act,createElement as h} from 'react'
const {JSDOM}=createRequire(import.meta.url)('jsdom')
registerHooks({load(url,ctx,next){
  if(url.endsWith('.css'))return {format:'module',shortCircuit:true,source:''}
  if(!url.endsWith('.jsx'))return next(url,ctx)
  const jsx=readFileSync(new URL(url),'utf8')
  return {format:'module',shortCircuit:true,source:transformSync(jsx,{loader:'jsx',format:'esm'}).code}
}})
const dom=new JSDOM('<main></main>',{url:'https://example.invalid/',pretendToBeVisual:true})
const w=dom.window
for(const name of ['window','document','navigator','CustomEvent','Event','HTMLElement']){
  Object.defineProperty(globalThis,name,{value:w[name],configurable:true})
}
globalThis.IS_REACT_ACT_ENVIRONMENT=true
const {createRoot}=await import('react-dom/client')
const {WorkspaceContext}=await import('../src/ui.jsx')
const {bindSession}=await import('../src/liveApi.js')
const {default:SalesDesk}=await import('../src/SalesDesk.jsx')
import {spawn} from 'node:child_process'
import {createInterface} from 'node:readline'
import {setTimeout as wait} from 'node:timers/promises'
const q=sel=>document.querySelector(sel)
const all=sel=>[...document.querySelectorAll(sel)]
const button=label=>all('button').find(b=>typeof label==='string'?b.textContent.trim()===label:label.test(b.textContent.trim()))
const body=()=>document.body.textContent
const errors=[]
w.scrollTo=w.HTMLElement.prototype.scrollIntoView=()=>{}
w.confirm=message=>{errors.push(message);return false}
w.HTMLDialogElement.prototype.showModal=function(){this.open=true}
w.HTMLDialogElement.prototype.close=function(){this.open=false}
w.matchMedia=globalThis.matchMedia=()=>({matches:false,addEventListener(){},removeEventListener(){}})
w.addEventListener('error',e=>errors.push(e.message))
async function until(fn,msg){
 for(let i=0;i<120;i++){
  if(errors.length)throw Error(JSON.stringify(errors))
  const result=fn()
  if(result)return result
  await act(async()=>wait(25))
 }
 throw Error('未出现 '+msg+' '+body().slice(0,600))
}
async function click(label){
 const el=label instanceof HTMLElement?label:await until(()=>{const b=button(label);return b&&!b.disabled&&b},label)
 await act(async()=>{el.click();await wait(15)})
}
async function fill(label,text){
 const el=label instanceof HTMLElement?label:all('label').find(l=>l.textContent.trim().startsWith(label))?.querySelector('input,textarea')
 assert.ok(el,label)
 await act(async()=>{
  Object.getOwnPropertyDescriptor(Object.getPrototypeOf(el),'value').set.call(el,text)
  el.dispatchEvent(new Event('input',{bubbles:true}))
 })
}
async function ledger(args,initial,test){
 const root=createRoot(q('main'))
 const child=spawn('python3',['-B',...args],{cwd:new URL('../../',import.meta.url),stdio:['pipe','pipe','inherit']})
 const pending=[],writes=[],reads=[],collections=[]
 const closed=new Promise(resolve=>child.once('close',code=>{
  for(const {reject} of pending.splice(0))reject(Error('演练账套意外退出 '+code))
  resolve(code)
 }))
 createInterface({input:child.stdout}).on('line',line=>pending.shift().resolve(JSON.parse(line)))
 const ask=data=>new Promise((resolve,reject)=>{
  if(child.exitCode!==null||child.stdin.destroyed)return reject(Error('演练账套已关闭'))
  pending.push({resolve,reject})
  child.stdin.write(JSON.stringify(data)+'\n')
 })
 try{
  const session=JSON.parse((await ask({path:'/api/session'})).body)
  bindSession(session.csrf)
  w.fetch=globalThis.fetch=async(path,opts={})=>{
    const url=new URL(path,w.location)
    assert.equal(url.origin,w.location.origin)
    const r=await ask({path:url.pathname+url.search,method:opts.method||'GET',body:opts.body||'',headers:opts.headers})
    if(opts.body){
      const data=JSON.parse(opts.body)
      writes.push(data.action)
      if(data.action==='invoice_need')assert.match(data.invoice_token,/^[0-9a-f]{64}$/)
    }
    else reads.push(r.body)
    if(r.status>=400)errors.push([url.pathname,r.status,r.body.slice(0,120)])
    return new Response(r.body,{status:r.status,headers:{'Content-Type':r.type}})
  }
  await act(async()=>root.render(h(WorkspaceContext.Provider,{value:{back:()=>{},guard:{current:null}}},
   h(SalesDesk,{session,initial,onCollection:(...args)=>collections.push(args)}))))
  await test({session,reads,writes,collections})
  assert.deepEqual(errors,[])
 }finally{
  await act(async()=>root.unmount())
  child.stdin.end()
  assert.equal(await closed,0)
 }
}
async function sales({session,reads,writes,collections}){
 assert.equal(session.role,'sales')
 await until(()=>button('SIM-0004'),'本人的销售单')
 assert.deepEqual(all('button').map(b=>b.textContent).filter(x=>x.startsWith('SIM-')).sort(),['SIM-0001','SIM-0004','SIM-0005'])
 assert.match(button('SIM-0004').closest('td').textContent,/网店\s+003100000000000004/)
 await click('SIM-0004')
 await until(()=>button('开票申请'),'销售单')
 assert.deepEqual(all('.sd-refs span').slice(0,2).map(el=>el.textContent.replace(/\s+/g,' ').trim()),
                  ['订单编号 SIM-0004','网店订单号 003100000000000004'])
 assert.doesNotMatch(body(),/成本|毛利|进项|供货价|供货单价|试算|批量开票/)
 const handoff=()=>q('[aria-label="本单财务交接"]')
 await until(()=>handoff()?.textContent.includes('待销售提交'),'财务交接卡')
 await click('去提交开票申请')
 await until(()=>button('专票'),'同一行的开票申请')
 for(const title of ['无需开票','专票']){
   await click(title)
   await until(()=>button(title)?.getAttribute('aria-pressed')==='true',title)
 }
 await click('申请开票')
 await click('提交财务审核')
 await until(()=>body().includes('待财务审核')&&button('查看进度'),'待财务审核')
 assert.doesNotMatch(body(),/未提交申请/)
 await until(()=>handoff()?.textContent.includes('待财务审核'),'提交后交接卡更新')
 assert.match(handoff().textContent,/接手：财务/)
 assert.doesNotMatch(handoff().textContent,/去审核申请/)
 await click('← 返回查销售单')
 await click('SIM-0001')
 await click('应收确认')
 await click('本人应收跟进')
 assert.deepEqual(collections,[['青禾优选','SIM-AR-001']])
 await click('← 返回查销售单')
 await click('SIM-0005')
 await click('售后工单')
 assert.ok(!all('option').some(o=>o.textContent==='已确认'))
 await fill('拟退 / 已退金额','3')
 await fill('售后说明','测试差额')
 const prompts=[]
 const previous=w.confirm
 w.confirm=msg=>{prompts.push(msg);return false}
 await click('应收确认')
 await click('← 返回查销售单')
 assert.equal(prompts.length,2)
 assert.ok(button('保存售后工单'))
 w.confirm=previous
 await click('保存售后工单')
 await until(()=>body().includes('工单 1 · 仅退款 · 处理中'),'工单记录')
 await click(q('.order-notes summary'))
 await fill(await until(()=>q('textarea[aria-label="新增订单备注"]'),'备注框'),'演练记录')
 await click('添加备注')
 await until(()=>body().includes('演练记录'),'已保存备注')
 assert.doesNotMatch(reads.join(''),/"(?:supply|cost|margin|profit|packing|fee|incoming_invoice)"\s*:/)
 assert.equal(writes.filter(action=>action==='invoice_need').length,2)
 assert.ok(writes.includes('after'))
 console.log('销售工作台通过 · 本人订单、开票需求和申请、应收跟进、售后工单、订单备注、成本隔离')
}
async function finance({writes}){
 const selection=()=>q('input[aria-label^="选择 SIM-0003 "]')
 await click(await until(selection,'已审核销售单'))
 assert.equal(button('导出税局开票表').disabled,false)
 await click('开票池')
 await click(/^待开票/)
 await until(()=>q('fieldset[data-pool-status="ready"] table'),'待开票列表')
 assert.equal(button('导出税局开票表'),undefined)
 assert.equal(selection(),null)
 await click(/^前往批量开票/)
 assert.equal((await until(selection,'批量开票选择框')).checked,false)
 assert.equal(button('导出税局开票表').disabled,true)
 await click('四方品名')
 const labels=()=>all('nav[aria-label="商品行业务"] button').map(b=>b.textContent)
 await until(()=>button('开票品名对应'),'直接打开已审核订单的品名对应')
 await until(()=>q('[aria-label="本单财务交接"]')?.textContent.includes('待登记交接'),'财务交接等待登记')
 await click('去登记交接')
 await until(()=>q('[aria-label="进销发票核对"]'),'同一行开票处理')
 assert.ok(button('登记财务交接'))
 await click('核价与进项')
 await click('开票品名对应')
 assert.deepEqual(labels(),['核价与成本','进项与品名','开票品名对应'])
 await click('销售与售后')
 await until(()=>button('财务开票'),'打开已审核订单')
 assert.deepEqual(labels(),['销售单','财务开票','应收确认','售后工单'])
 await click('核价与进项')
 assert.deepEqual(labels(),['核价与成本','进项与品名','开票品名对应'])
 await click('进项与品名')
 assert.match(q('[aria-label="进项商品资料"]').textContent,/商品名称.*规格.*条码.*SKU/)
 await click('← 返回批量开票')
 await until(selection,'回到原批量清单')
 await click('查销售单')
 await click('SIM-0003')
 await until(()=>button('财务开票'),'查询销售单默认进入销售业务组')
 assert.deepEqual(labels(),['销售单','财务开票','应收确认','售后工单'])
 assert.deepEqual(writes,[])
 console.log('批量开票通过 · 独立入口、待开票跳转、清空旧选择、无写入')
}
try{
 await ledger(['qa/sales_desk_wsgi.py'],'source',sales)
 await ledger(['qa/p0_wsgi.py','--tax'],'bulk',finance)
}finally{dom.window.close()}
