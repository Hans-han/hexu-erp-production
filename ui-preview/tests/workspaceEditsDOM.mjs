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
const {default:AdMonitor}=await import('../src/AdMonitor.jsx')
const {default:SalesDesk}=await import('../src/SalesDesk.jsx')
const root=createRoot(document.querySelector('main'))
const today='2026-12-02'
const session={today,role:'finance',username:'local',desk_writes:['/api/sales-desk','/api/ad-monitor']}
const source={order_no:'S1',line_id:'A',source_signature:'local',sku:'001',goods_name:'测试',
  ordered_at:'2026-11-30 12:00:00',status:'9090',qty:3,sale_cents:3500,client:'',brand:'',platform:'',block:''}
const sales={version:1,rights:{source:true,edit:true,finance:true},platforms:[],plans:[],rates:[],rules:[],
  live:{row:source,signature:'local'},snapshot:{state:'ready',total:1,limit:50,offset:0,rows:[source],start:'2026-11-30',end:today}}
const ads={today,day:today,editable:true,summary:{start:'2026-11-25',end:'2026-12-01',kind:'monitor',missing_days:[]},
  rows:[{account_id:'001',company_id:'01',customer:'客户',name:'测试',missing:[],latest:{standard_cents:300},
    editable_balance:true,editable_split:true,balance_version:0,split_version:0}]}
bindSession('local-only')
let complete
globalThis.fetch=async (url,options)=>{
  if(options.method==='POST')return new Promise(resolve=>{complete=()=>resolve(Response.json({ok:true,version:1,day:today,account_id:'001'}))})
  return Response.json(String(url).includes('/ad-monitor')?ads:sales)
}
const guard={current:null}
let confirmations=0,allowed=false,backs=0
w.confirm=()=>{confirmations++;return allowed}
function back(){if(guard.current())backs++}
const mount=(component,props={})=>act(async()=>root.render(h(WorkspaceContext.Provider,
  {value:{guard,back}},h(component,{key:props.initial,session,close:back,...props}))))
const find=s=>{const el=document.querySelector(s);assert.ok(el,s);return el}
const click=label=>act(async()=>{
  const el=[...document.querySelectorAll('button')].find(b=>b.textContent.includes(label))
  assert.ok(el,label)
  el.click()
})
const fill=(selector,value)=>act(async()=>{
  const el=find(selector)
  el.focus()
  Object.getOwnPropertyDescriptor(Object.getPrototypeOf(el),'value').set.call(el,value)
  el.dispatchEvent(new Event('input',{bubbles:true}))
})
function expectSafe(){
  const before=confirmations
  assert.equal(guard.current(),true)
  assert.equal(confirmations,before)
}
function expectProtected(){
  const before=confirmations
  assert.equal(guard.current(),false)
  assert.equal(confirmations,before+1)
}
try{
  await mount(AdMonitor)
  await fill('[aria-label="筛选监控账户"]','测试')
  await click('测试')
  await click('登记推广明细')
  expectSafe()
  await fill('form.am-evidence input[required]','A')
  expectProtected()
  await click('取消')
  expectSafe()
  await click('登记单户余额')
  await fill('form.am-evidence input[inputmode=decimal]','100')
  await fill('form.am-evidence input[type=time]','10:30')
  await fill('form.am-evidence input[maxlength]','单据')
  await click('核对登记')
  await click('确认登记')
  const whileSaving=confirmations
  assert.equal(guard.current(),false)
  assert.equal(confirmations,whileSaving)
  await act(async()=>complete())
  expectSafe()
  const paste='[aria-label="粘贴方舟明细"]'
  await fill(paste,'001 5 10:00 单据')
  expectProtected()
  await fill(paste,'')
  expectSafe()
  await mount(SalesDesk,{initial:'batch'})
  await fill('[aria-label="搜索待核价商品"]','测试')
  expectSafe()
  await fill('[aria-label="粘贴归属表"]','草稿')
  expectProtected()
  await fill('[aria-label="粘贴归属表"]','')
  expectSafe()
  await mount(SalesDesk,{initial:'price',order:source})
  const client='[data-price-draft] input[list=sd-clients]'
  await fill(client,'批发客户')
  expectProtected()
  await click('进项与品名')
  expectProtected()
  await click('核价与成本')
  assert.equal(find(client).value,'批发客户')
  await fill(client,'')
  expectSafe()
  await mount(SalesDesk,{initial:'incoming',order:source})
  expectSafe()
  await fill('.incoming-form input','供方')
  const count=confirmations
  await click('返回订单列表')
  assert.equal(backs,0)
  assert.equal(confirmations,count+1)
  allowed=true
  await click('返回订单列表')
  assert.equal(backs,1)
  assert.equal(confirmations,count+2)
  console.log('PASS 广告与销售编辑保护、撤销、只读筛选、进项返回只确认一次')
}finally{
  await act(async()=>root.unmount())
  w.close()
}
