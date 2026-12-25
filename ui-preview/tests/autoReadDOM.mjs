// NODE_PATH with jsdom 26, no real network or customer data.
import {createRequire} from 'node:module'
import assert from 'node:assert/strict'
import {readFileSync} from 'node:fs'
import {setTimeout as wait} from 'node:timers/promises'
import React from 'react'
import {useRead,bindSession} from '../src/liveApi.js'
import {hasStaleReads,beginWrite} from '../src/readCycle.js'
const {JSDOM}=createRequire(import.meta.url)('jsdom')
const dom=new JSDOM('<main></main>',{url:'https://example.invalid',pretendToBeVisual:true})
const w=dom.window
for(const name of ['window','document','navigator','CustomEvent','Event','HTMLElement']){
 Object.defineProperty(globalThis,name,{value:w[name],configurable:true})
}
const {createRoot}=await import('react-dom/client')
const root=createRoot(document.querySelector('main'))
const requests=[], clock=Date.now
let response=1, finish, state, hidden=false, online=true, time=clock()
Object.defineProperty(document,'hidden',{get:()=>hidden})
Object.defineProperty(navigator,'onLine',{get:()=>online})
Date.now=()=>time
const fire=async(ms=61000,target=w,name='focus')=>{
 time+=ms
 target.dispatchEvent(new w.Event(name))
 await wait(22)
}
globalThis.fetch=async(path,opts)=>{
 requests.push({path,method:opts.method,signal:opts.signal})
 if(response==='slow')return new Promise(resolve=>{finish=()=>resolve(Response.json({value:-10}))})
 if(response==='fail')throw Error()
 if(response==='deny')return Response.json({},{status:403})
 return Response.json({value:response})
}
function Demo(props){
 state=useRead(props.path,{auto:true,paused:props.paused,validate:d=>{
   if(typeof d.value!=='number')throw Error()
   return {amount:d.value}
 }})
 return React.createElement('input',{defaultValue:'draft'})
}
async function view(paused=false,path='/api/trade/stock'){
 root.render(React.createElement(Demo,{path,paused}))
 await wait(35)
}
try{
 bindSession('test')
 await view()
 assert.equal(state.data.amount,1)
 const field=document.querySelector('input')
 field.value='unsaved'
 const first=state.data
 await fire()
 assert.equal(state.data,first)
 assert.equal(requests.length,2)
 response=2
 hidden=true
 await fire(190000,document,'visibilitychange')
 assert.equal(requests.length,2)
 hidden=false
 await fire(0,document,'visibilitychange')
 await fire(0)
 assert.equal(requests.length,3)
 assert.equal(state.data.amount,2)
 response=3
 await view(true)
 await fire()
 assert.equal(requests.length,3)
 await view(false)
 assert.equal(state.data.amount,3)
 assert.equal(requests.length,4)
 field.focus()
 await fire()
 assert.equal(requests.length,4)
 field.blur()
 response='slow'
 await fire(0)
 await fire()
 assert.equal(requests.length,5)
 assert.equal(state.loading,false)
 const finishWrite=beginWrite()
 finishWrite()
 finish()
 await wait(20)
 assert.equal(state.data.amount,3)
 response='fail'
 await fire()
 assert.ok(state.stale&&hasStaleReads())
 assert.equal(state.data.amount,3)
 online=false
 await fire()
 assert.equal(requests.length,6)
 response=4
 online=true
 await fire(0,w,'online')
 assert.equal(state.data.amount,4)
 assert.ok(!hasStaleReads())
 assert.equal(document.querySelector('input'),field)
 assert.equal(field.value,'unsaved')
 response='slow'
 await fire()
 const obsolete=requests.at(-1)
 response=5
 await view(false,'/api/trade/groups')
 assert.ok(obsolete.signal.aborted)
 finish()
 await wait(20)
 assert.equal(state.data.amount,5)
 response='deny'
 await fire()
 assert.equal(state.data,null)
 assert.equal(state.error,'无权访问该数据')
 const stopped=requests.length
 await fire()
 assert.equal(requests.length,stopped)
 assert.ok(requests.every(r=>r.method==='GET'))
 console.log('通过 · 只读更新、后台合并、断网恢复、编辑保护、在途写入、切页取消、权限撤销')
}finally{
 root.unmount()
 Date.now=clock
 w.close()
}

const asset=ext=>readFileSync(new URL('../../static/compact-ads.'+ext,import.meta.url),'utf8')
const page=new JSDOM(asset('html'),{runScripts:'outside-only',pretendToBeVisual:true,url:'https://example.invalid'})
const {window:panel}=page
const el=id=>panel.document.getElementById(id)
let tick,level=1
panel.setInterval=(fn,period)=>{assert.equal(period,60000);tick=fn}
panel.fetch=async(path,{method})=>{
 assert.equal(method,'GET')
 if(path==='/api/session')return Response.json({authenticated:true,ad_scoped:true,demo:false,csrf:'fixture',today:'2026-12-15'})
 if(level==='fail')throw Error()
 if(level==='deny')return Response.json({},{status:403})
 return Response.json({day:'2026-12-15',rows:[{client:'样例甲',account_id:'12',daily_cents:100*level,reported_days:1}]})
}
try{
 panel.eval(asset('js'))
 await wait(15)
 assert.ok(el('refresh').hidden)
 el('search').value='样例'
 const table=panel.document.querySelector('tbody')
 assert.match(table.textContent,/1\.00/)
 level=2
 tick()
 assert.match(table.textContent,/1\.00/)
 await wait(15)
 assert.match(table.textContent,/2\.00/)
 assert.equal(el('search').value,'样例')
 level='fail'
 tick()
 await wait(15)
 assert.equal(table.textContent,'')
 assert.match(el('status').textContent,/无法确认访问权限/)
 assert.ok(!el('refresh').hidden)
 level=3
 tick()
 await wait(15)
 assert.match(table.textContent,/3\.00/)
 level='deny'
 tick()
 await wait(15)
 assert.equal(table.textContent,'')
 assert.match(el('status').textContent,/权限已变化/)
 console.log('通过 · 限定广告账号更新无闪屏、失败重试、失权清空')
}finally{panel.close()}
