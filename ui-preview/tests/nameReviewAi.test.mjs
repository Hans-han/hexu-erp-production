import test from 'node:test'
import assert from 'node:assert/strict'
import {build} from 'esbuild'
import {createRequire} from 'node:module'
import {fileURLToPath} from 'node:url'
import React from 'react'
import {renderToStaticMarkup} from 'react-dom/server'

const result=await build({
 entryPoints:[fileURLToPath(new URL('../src/NameReview.jsx',import.meta.url))],
 platform:'node',format:'cjs',bundle:true,write:false,external:['react','react-dom'],loader:{'.css':'empty'}
})
const normalRequire=createRequire(import.meta.url)
const products=['30ml','90ml'].map((spec,i)=>({sku:'JKY:1:'+(i+1),owner:'甲厂',name:'润肤乳',spec}))
const row={row:2,owner:'甲厂',name:'润肤乳',spec:'大瓶',sku:'',options:products.map(product=>({
 sku:product.sku,product,reason:'同名多规格',score:79
}))}
const item={row,issue:'规格文本不同',product:products[0]}

// Exercise the isolated event handlers without a browser, server or network.
function fixture(){
 let proposal=null
 const key={current:{value:''}}
 const hooks={...React,useState:initial=>[proposal??initial,v=>{proposal=v}],useRef:()=>key}
 const mod={exports:{}}
 new Function('module','exports','require',result.outputFiles[0].text)(
  mod,mod.exports,name=>name==='react'?hooks:normalRequire(name))
 const calls=[],applied=[]
 const props={revision:4,rows:[item],act:fn=>fn(),apply:items=>applied.push(items),
  call:async(action,body)=>{
   calls.push({action,...body})
   assert.equal(action,'names_ai')
   if(body.mode==='preview')return {preview:[{原商品:['润肤乳','大瓶'],候选:[['润肤乳','30ml'],['润肤乳','90ml']]}],receipt:'example'}
   return {suggestions:[{row:2,sku:products[1].sku}]}
  }}
 const panel=changes=>mod.exports.NameAnalysis({...props,...changes})
 return {panel,key,calls,applied,ReviewRow:mod.exports.ReviewRow}
}
function button(view,text){
 const nodes=[]
 const collect=v=>{
  if(Array.isArray(v)){v.forEach(collect);return}
  if(v?.props?.onClick)nodes.push(v)
  if(v?.props?.children)collect(v.props.children)
 }
 collect(view)
 const btn=nodes.find(v=>renderToStaticMarkup(v).includes(text))
 assert.ok(btn,text)
 return btn.props.onClick()
}
test('本地预览不发送密钥，取消不触发付费调用，确认仅发起一次',async()=>{
 const {panel,key,calls,applied}=fixture()
 assert.equal(panel({rows:[]}),null)
 assert.doesNotMatch(renderToStaticMarkup(panel()),/type="password"/)
 await button(panel(),'预览 DeepSeek 校对')
 assert.equal(calls[0].mode,'preview')
 assert.ok(!('api_key' in calls[0]))
 assert.deepEqual(calls[0].entries[0].options,products.map(p=>p.sku))
 assert.match(renderToStaticMarkup(panel()),/润肤乳 · 大瓶/)
 await button(panel(),'取消')
 assert.equal(calls.length,1)
 await button(panel(),'预览 DeepSeek 校对')
 await assert.rejects(button(panel(),'确认自费校对'),/API Key/)
 assert.equal(calls.length,2)
 key.current.value='mock-local-key'
 await button(panel(),'确认自费校对')
 assert.equal(key.current.value,'')
 assert.equal(calls.length,3)
 assert.equal(calls[2].confirm_self_pay,true)
 assert.equal(calls[2].confirm_analysis,true)
 assert.equal(calls[2].receipt,'example')
 assert.equal(calls[2].api_key,'mock-local-key')
 assert.deepEqual(applied,[[{row:2,sku:'JKY:1:2'}]])
})
test('两列校对预览保留表内库存全称和候选顺序，预览不发送密钥也不改选',async()=>{
 const {panel,calls,applied}=fixture()
 const rows=[{...item,row:{...row,stock_name:'库存名称'}}]
 await button(panel({rows}),'预览 DeepSeek 校对')
 assert.equal(calls[0].entries[0].stock_name,'库存名称')
 assert.deepEqual(calls[0].entries[0].options,products.map(p=>p.sku))
 assert.ok(!('api_key' in calls[0]))
 assert.equal(applied.length,0)
})
test('建议保留原选择、评分和差异，须由用户主动改选',async()=>{
 const {ReviewRow}=fixture()
 const changes=[]
 const view=ReviewRow({item:{...item,row:{...row,aiSku:'JKY:1:2'}},products,change:v=>changes.push(v)})
 const html=renderToStaticMarkup(view)
 assert.match(html,/DeepSeek 建议/)
 assert.match(html,/规格文本不同/)
 assert.match(html,/79 分/)
 assert.match(html,/value="JKY:1:1" selected=""/)
 assert.doesNotMatch(html,/checked=""/)
 assert.deepEqual(changes,[])
 await button(view,'改选此项并重新核对')
 assert.deepEqual(changes,[{sku:'JKY:1:2'}])
})
test('助手已填密钥不回显，不接受候选以外的落地建议',async()=>{
 const {panel,applied}=fixture()
 const credential={current:'example-key-in-assistant'}
 await button(panel({credential}),'预览 DeepSeek 校对')
 const view=panel({credential,call:async()=>({suggestions:[{row:2,sku:'伪造货号'}]})})
 assert.doesNotMatch(renderToStaticMarkup(view),/example-key-in-assistant|type="password"/)
 await assert.rejects(button(view,'确认自费校对'),/未获取有效建议/)
 assert.equal(applied.length,0)
})
