// Local synthetic administrator, no HTTP session or customer data required.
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
  stdin:{contents:"export {default as StaffAdmin} from './StaffAdmin.jsx';export {bindSession} from './liveApi.js';export {WorkspaceContext} from './ui.jsx'",
    resolveDir:fileURLToPath(new URL('../src/',import.meta.url))},
  platform:'node',format:'cjs',bundle:true,write:false,external:['react','react-dom'],loader:{'.css':'empty'}
})
const mod={exports:{}}
new Function('module','exports','require',code.outputFiles[0].text)(mod,mod.exports,require)
const {StaffAdmin,bindSession,WorkspaceContext}=mod.exports
const {createRoot}=await import('react-dom/client')
const root=createRoot(document.querySelector('main'))
const seller={user_id:9,name:'seller-a',role:'sales',display_name:'王小林',enabled:1,version:'v1',
  sales_scope:{owner:'seller-a',platforms:[],revision:0}}
const calls=[]
globalThis.fetch=async(url,opts)=>{
  if(opts.method==='POST'){
    const body=JSON.parse(opts.body)
    calls.push({url,body})
    seller.sales_scope={...body.sales_scope,revision:1}
    return Response.json({ok:true})
  }
  return Response.json({rows:[seller]})
}
async function until(check,label){
  for(let i=0;i<100;i++){
    if(check())return
    await wait(20)
  }
  assert.fail('未出现 '+label)
}
const button=label=>[...document.querySelectorAll('button')].find(b=>b.textContent===label)
const edit=(field,value)=>{
  Object.getOwnPropertyDescriptor(w.HTMLInputElement.prototype,'value').set.call(field,value)
  field.dispatchEvent(new Event('input',{bubbles:true}))
}
try{
  bindSession('fixture')
  const app=React.createElement(StaffAdmin,{session:{role:'admin',username:'admin',unified_admin:true}})
  root.render(React.createElement(WorkspaceContext.Provider,{value:{guard:{current:null}}},app))
  await until(()=>button('销售范围'),'销售范围')
  button('销售范围').click()
  await until(()=>button('保存销售范围'),'员工范围编辑')
  const [owner,platforms]=document.querySelectorAll('form.staff-form input')
  assert.equal(owner.value,'seller-a')
  assert.ok(button('保存销售范围').disabled)
  edit(owner,'王小林')
  edit(platforms,'网店，网店')
  await wait(20)
  button('保存销售范围').click()
  await until(()=>document.querySelector('[role=alert]')?.textContent.includes('重复'),'重复平台校验')
  assert.equal(calls.length,0)
  edit(platforms,'网店，内销')
  await wait(20)
  button('保存销售范围').click()
  await until(()=>button('销售范围')&&document.querySelector('article').textContent.includes('网店、内销'),'销售范围回读')
  assert.deepEqual(calls,[{url:'/api/staff/modules',body:{username:'seller-a',version:'v1',sales_scope:{owner:'王小林',platforms:['网店','内销']}}}])
  assert.equal(button('模块权限'),undefined)
  console.log('已验证销售范围编辑、重复校验和保存后权限回读')
}finally{
  root.unmount()
  w.close()
}
