// Real PriceGroups drawer and project WSGI fixtures, no production connections or asset build.
import assert from 'node:assert/strict'
import {registerHooks} from 'node:module'
import {readFileSync} from 'node:fs'
import {transformSync} from 'esbuild'
import {spawn} from 'node:child_process'
import {createInterface} from 'node:readline'
import {setTimeout as wait} from 'node:timers/promises'
import React,{act,createElement as h} from 'react'
import {JSDOM} from 'jsdom'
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
w.HTMLDialogElement.prototype.showModal=function(){this.open=true}
w.HTMLDialogElement.prototype.close=function(){this.open=false}
const {createRoot}=await import('react-dom/client')
const {bindSession}=await import('../src/liveApi.js')
const {default:Groups}=await import('../src/PriceGroups.jsx')
const q=sel=>document.querySelector(sel)
const button=text=>[...document.querySelectorAll('button')].find(b=>b.textContent.trim()===text)
const text=()=>document.body.textContent
async function until(fn){
  for(let i=0;i<120;i++){
    if(fn())return
    await act(()=>wait(20))
  }
  throw Error(text().slice(0,700))
}
async function click(node){
  const b=typeof node==='string'?button(node):node
  assert.ok(b&&!b.disabled,'button missing or disabled: '+node)
  await act(async()=>{b.click();await wait(15)})
}
async function input(selector,value){
  const el=q(selector)
  await act(async()=>{
    Object.getOwnPropertyDescriptor(Object.getPrototypeOf(el),'value').set.call(el,value)
    el.dispatchEvent(new Event('input',{bubbles:true}))
  })
}
const root=createRoot(q('main'))
const pending=[],writes=[],opened=[]
const child=spawn('python3',['-B','qa/p0_wsgi.py','--sales'],{cwd:new URL('../../',import.meta.url),stdio:['pipe','pipe','inherit']})
const closed=new Promise(resolve=>child.once('close',code=>{
  for(const {reject} of pending.splice(0))reject(Error('模拟账套退出 '+code))
  resolve(code)
}))
createInterface({input:child.stdout}).on('line',line=>pending.shift().resolve(JSON.parse(line)))
const ask=data=>new Promise((resolve,reject)=>{
  pending.push({resolve,reject})
  child.stdin.write(JSON.stringify(data)+'\n')
})
try{
  const session=JSON.parse((await ask({path:'/api/session'})).body)
  bindSession(session.csrf)
  w.fetch=globalThis.fetch=async(path,opts={})=>{
    assert.ok(path.startsWith('/api/sales-desk'))
    const r=await ask({path,method:opts.method||'GET',body:opts.body||'',headers:opts.headers})
    if(opts.body)writes.push(JSON.parse(opts.body))
    return new Response(r.body,{status:r.status,headers:{'Content-Type':r.type}})
  }
  let changes=0
  w.addEventListener('hexu:group-priced',()=>changes++)
  await act(async()=>root.render(h(Groups,{q:'',day:session.today,client:'青禾优选',openDesk:(...args)=>opened.push(args)})))
  await click('跨页分组核价')
  await until(()=>button('可确认 1'))
  assert.ok(text().includes('SIM-0006')&&text().includes('¥48.00')&&text().includes('¥78.00'))
  await click('单独核对 1')
  assert.match(text(),/SIM-0018/)
  await click('单独核对')
  assert.equal(opened[0][1].initial,'price')
  assert.equal(writes.length,0)
  await click('跨页分组核价')
  await until(()=>button('缺供货价 1'))
  await click('缺供货价 1')
  assert.match(text(),/SIM-0007/)
  await input('[placeholder="填一次"]','16.01')
  assert.match(text(),/¥48.03/)
  await click('可确认 1')
  await click('缺供货价 1')
  assert.equal(q('[placeholder="填一次"]').value,'16.01')
  w.confirm=()=>false
  await click('返回列表')
  assert.ok(button('确认核价 1 行'))
  w.confirm=()=>true
  const check=()=>q('.pg-item > label input')
  await click(check())
  assert.equal(button('确认核价 1 行').disabled,true)
  await input('[placeholder="供方报价单或核对记录"]','模拟供货报价')
  assert.equal(check().checked,false)
  await click(check())
  await click('确认核价 1 行')
  await until(()=>button('缺供货价 0'))
  assert.deepEqual([writes[0].supply,writes[0].note],[1601,'模拟供货报价'])
  assert.ok(text().includes('SIM-0006'))
  await click(q('.pg-item details summary'))
  const selected=()=>q('.pg-item details input')
  await click(selected())
  assert.ok(button('确认核价 0 行').disabled)
  await click(selected())
  await click(check())
  await click('确认核价 1 行')
  await until(()=>button('可确认 0'))
  assert.match(text(),/SIM-0018/)
  assert.deepEqual(writes.map(w=>w.action),['group_price','group_price'])
  await click('返回列表')
  assert.equal(changes,1)
  console.log('分组核价通过 · 预览两价、排除行、手工补价、依据复核、零录入确认、冲突单跳转、更新订单列表')
}finally{
  await act(async()=>root.unmount())
  child.stdin.end()
  assert.equal(await closed,0)
  w.close()
}
