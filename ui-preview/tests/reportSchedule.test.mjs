import assert from 'node:assert/strict'
import test from 'node:test'
import {readFileSync} from 'node:fs'
import {createRequire} from 'node:module'
import {transformSync} from 'esbuild'
import React,{act} from 'react'
import {createRoot} from 'react-dom/client'
import {JSDOM} from 'jsdom'

test('个人订阅归档需明确开启，编辑回显，权限制约和归档结果均可见',async()=>{
 const source=readFileSync(new URL('../src/ReportSchedule.jsx',import.meta.url),'utf8')
 const code=transformSync(source,{loader:'jsx',format:'cjs'}).code
 const mod={exports:{}},req=createRequire(import.meta.url),requests=[]
 const data={watches:[],workerAlive:true,archiveReady:true,previewReady:true,feishuReady:false}
 const post=async(path,payload)=>{
  assert.equal(path,'/api/agent/chat')
  if(payload.focus==='list')return data
  requests.push(payload)
  data.watches=[{...payload,text:'本周订单',archiveNote:'已存入我的资料空间'}]
  return data
 }
 new Function('module','require',code)(mod,k=>k==='./liveApi.js'?{post}:req(k))
 const {ScheduleForm,ScheduleList}=mod.exports
 const dom=new JSDOM('<main></main>',{pretendToBeVisual:true})
 const globals={window:dom.window,document:dom.window.document,Event:dom.window.Event,IS_REACT_ACT_ENVIRONMENT:true}
 const restore=Object.fromEntries(Object.keys(globals).map(k=>[k,globalThis[k]]))
 Object.assign(globalThis,globals)
 const root=createRoot(document.querySelector('main'))
 let message=''
 const render=token=>act(async()=>root.render(React.createElement(ScheduleForm,{token,done:m=>{message=m}})))
 const archive=()=>document.querySelector('option[value=save]')?.parentElement
 const select=async value=>act(async()=>{
  archive().value=value
  archive().dispatchEvent(new Event('change',{bubbles:true}))
 })
 try{
  await render('one')
  assert.equal(archive().value,'off')
  await select('save')
  assert.match(document.body.textContent,/卡片展示行/)
  await act(async()=>document.querySelector('button').click())
  assert.deepEqual(requests,[{focus:'schedule',ref:'one',clock:'09:00',minimum:0,feishu:false,preview:false,autoArchive:true}])
  assert.match(message,/自动归档/)
  await act(async()=>root.render(React.createElement(ScheduleList,{data})))
  assert.match(document.body.textContent,/已存入我的资料空间/)
  await render('one')
  assert.equal(archive().value,'save')
  data.archiveReady=false
  await render('two')
  assert.equal(archive(),undefined)
  await render('one')
  assert.equal(document.querySelector('button').disabled,true)
  await select('off')
  assert.equal(document.querySelector('button').disabled,false)
  assert.equal(requests.length,1)
 }finally{
  await act(async()=>root.unmount())
  dom.window.close()
  Object.assign(globalThis,restore)
 }
})
