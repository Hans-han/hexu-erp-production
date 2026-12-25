// Optional source test with jsdom 26 in NODE_PATH. Only simulated data is used.
import assert from 'node:assert/strict'
import {createRequire,registerHooks} from 'node:module'
import {readFileSync} from 'node:fs'
import {transformSync} from 'esbuild'
import React,{act,createElement as h} from 'react'
const {JSDOM}=createRequire(import.meta.url)('jsdom')
registerHooks({load(url,ctx,next){
 if(url.endsWith('.css'))return {format:'module',shortCircuit:true,source:''}
 if(url.endsWith('.jsx'))return {format:'module',shortCircuit:true,source:transformSync(readFileSync(new URL(url),'utf8'),{loader:'jsx',format:'esm'}).code}
 return next(url,ctx)
}})
const dom=new JSDOM('<main></main>',{url:'https://example.invalid/',pretendToBeVisual:true}),w=dom.window
for(const name of ['window','document','navigator','CustomEvent','Event','HTMLElement']){
 Object.defineProperty(globalThis,name,{value:w[name],configurable:true})
}
globalThis.IS_REACT_ACT_ENVIRONMENT=true
const {createRoot}=await import('react-dom/client')
const {bindSession}=await import('../src/liveApi.js')
const {default:TaxExport}=await import('../src/TaxExport.jsx')
const root=createRoot(document.querySelector('main'))
const rows=['key-a','key-b'].map(id=>({
 source:{order_no:'order-'+id,line_id:id},sku:'0001',status:'ready',tax_verified:true,net:2500,
 invoice:{title:{title:'试验企业',tax:'A'.repeat(18)},amount:2500,out_qty:2,name:'下游开票名',kind:'专票',incoming:'保密',in_no:'保密'}
}))
const bytes=new Uint8Array([80,75,3,4,1,2,3,4]),encoded=Buffer.from(bytes).toString('base64')
const serials=['0'.repeat(20),'1'.repeat(20)]
const requests=[],downloads=[]
let mismatch=true,refs,reset=0
const timeout=globalThis.setTimeout
globalThis.setTimeout=(fn,ms,...args)=>{
 const timer=timeout(fn,ms,...args)
 if(ms===30000)timer.unref()
 return timer
}
w.HTMLAnchorElement.prototype.click=function(){
 downloads.push(this.download)
 URL.revokeObjectURL(this.href)
}
bindSession('sim-only')
globalThis.fetch=async(path,options)=>{
 assert.equal(path,'/api/sales-desk')
 assert.equal(options.method,'POST')
 const body=JSON.parse(options.body)
 if(body.action==='tax_arrange'){
  const row={source:'粘贴第1行',choices:['key-a'],issues:[],fields:{code:'1234567890123456789'},values:{code:'1234567890123456789'}}
  return Response.json({ok:true,version:72,parts:[row]})
 }
 requests.push(body)
 return Response.json({ok:true,draft:false,missing_codes:0,version:mismatch?73:72,mode:body.mode,count:2,total_cents:5000,serials,filename:body.mode+'.xlsx',content:encoded})
}
const mount=items=>act(async()=>root.render(h(TaxExport,{rows:items,version:72,cancel:()=>reset++,handoff:info=>{refs=info},sample:true})))
const query=selector=>document.querySelector(selector)
const button=text=>{
 const b=[...document.querySelectorAll('button')].find(el=>el.textContent.includes(text))
 assert.ok(b,text)
 return b
}
const click=text=>act(async()=>{button(text).click()})
const input=(name,val)=>act(async()=>{
 const field=[...document.querySelectorAll('label')].find(el=>el.textContent.includes(name)).querySelector('input,select')
 Object.getOwnPropertyDescriptor(Object.getPrototypeOf(field),'value').set.call(field,val)
 field.dispatchEvent(new Event(field.tagName==='SELECT'?'change':'input',{bubbles:true}))
})
const confirm=()=>act(async()=>{query('input[type=checkbox]').click()})
const pick=async name=>act(async()=>{
 const field=query('input[aria-label="税局通用空白模板"]')
 Object.defineProperty(field,'files',{value:[{name,size:bytes.length,arrayBuffer:async()=>bytes.buffer}],configurable:true})
 field.dispatchEvent(new Event('change',{bubbles:true}))
})
try{
 await mount([{...rows[0],tax_verified:false}])
 assert.match(query('[role=alert]').textContent,/进项整票/)
 assert.equal(query('form'),null)
 await mount(rows)
 assert.equal(query('select').value,'')
 assert.deepEqual([...query('select').options].map(o=>o.value),['','13','9','6'])
 assert.equal(document.querySelectorAll('article').length,1)
 assert.match(query('.tx-summary').textContent,/专票 2 张/)
 assert.ok(!query('.tx-summary').textContent.includes('普票'))
 assert.equal(button('下一步').disabled,true)
 await click('填入演练资料')
 assert.ok(query('.tx-evidence'),'示例直接整理')
 await click('撤销整理')
 assert.match(query('textarea').value,/单位：件，税率：13%/)
 assert.equal(query('select').value,'')
 assert.equal(query('.tx-format select').value,'general')
 assert.deepEqual([...query('.tx-format select').options].map(o=>o.textContent),['通用格式','税局空白模板','参考样表'])
 assert.equal(button('下一步').disabled,true)
 assert.ok(!query('main').textContent.includes('填入演练资料'))
 assert.equal(requests.length,0)
 await click('清空输入')
 assert.equal(query('.tx-intake-actions .btn-primary'),null)
 await input('导出格式','reference')
 await input('销方名称','测试公司')
 assert.ok(!query('main').textContent.includes('税收分类编码'))
 await input('税率','13')
 await input('单位','盒')
 await click('下一步')
 assert.ok(button('下载草稿').disabled)
 assert.ok(!query('main').textContent.includes('登记交接'))
 await click('上一步')
 for(let i=0;i<2;i++){
   if(i)await click('继续补资料')
   await act(async()=>{
     const area=query('textarea')
     Object.getOwnPropertyDescriptor(Object.getPrototypeOf(area),'value').set.call(area,'税收编码 1234567890123456789')
     area.dispatchEvent(new Event('input',{bubbles:true}))
   })
   await click('整理并填入')
 }
 await click('继续补资料')
 await click('取消补充')
 assert.equal(query('textarea'),null)
 assert.equal(document.querySelectorAll('.tx-evidence li').length,1)
 assert.match(query('.tx-evidence').textContent,/粘贴内容2 条/)
 assert.doesNotMatch(query('main').textContent,/第\s*\d+\s*次|本次填入|1234567890123456789/)
 assert.equal(document.querySelectorAll('.tx-fields input,.tx-fields select').length,3)
 await click('下一步')
 assert.equal(document.querySelectorAll('tbody tr').length,2)
 assert.ok(!query('main').textContent.includes('保密'))
 assert.equal(button('下载参考样表').disabled,true)
 await confirm()
 await click('下载参考样表')
 assert.equal(downloads.length,0)
 assert.match(query('[role=alert]').textContent,/已变化/)
 assert.equal(button('下载参考样表').disabled,true)
 mismatch=false
 await confirm()
 await click('下载参考样表')
 assert.deepEqual(downloads,['reference.xlsx'])
 assert.equal(requests[1].template,'')
 assert.equal(requests[1].entries.length,2)
 assert.equal(query('[data-tax-export]').dataset.taxExport,'ready')
 assert.ok(!query('main').textContent.includes('登记交接'))
 await click('上一步')
 await input('导出格式','template')
 await pick('财务待开票明细_test.xlsx')
 assert.match(query('[role=alert]').textContent,/内部表格/)
 assert.equal(button('下一步').disabled,true)
 await pick('空白模板.xlsx')
 await click('下一步')
 assert.equal(button('下载税局导入表').disabled,true)
 await confirm()
 await click('下载税局导入表')
 assert.deepEqual(downloads,['reference.xlsx','template.xlsx'])
 assert.deepEqual(requests.at(-1),{
  action:'tax_export',version:72,seller:'测试公司',confirmed:true,mode:'template',template:encoded,
  entries:rows.map(r=>({line_id:r.source.line_id,code:'1234567890123456789',rate:'13',unit:'盒',spec:''}))
 })
 assert.equal(refs,undefined)
 await click('登记交接')
 assert.deepEqual(refs,{'key-a':serials[0],'key-b':serials[1]})
 assert.equal(reset,0)
 console.log('通过 · 税局模板和参考表、未核整票、同组复用、确认、过期阻断与交接流水预填')
}finally{
 globalThis.setTimeout=timeout
 await act(async()=>root.unmount())
 w.close()
}
