// Run from ui-preview: node --test tests/priceSync.mjs. No backend or account required.
import assert from 'node:assert/strict'
import {after,before,test} from 'node:test'
import {existsSync} from 'node:fs'
import {build} from 'esbuild'
import {chromium} from 'playwright-core'

let browser,js,css
const base='https://erp.invalid',url=base+'/api/sales-desk'
const button=(root,name)=>root.getByRole('button',{name,exact:true})
const exact=(root,text)=>root.getByText(text,{exact:true}).first().waitFor()
const tick=p=>p.clock.fastForward(61000)
before(async()=>{
 const result=await build({bundle:true,write:false,format:'iife',outdir:'test-output',
   define:{'process.env.NODE_ENV':'"production"'},
   stdin:{loader:'jsx',resolveDir:process.cwd(),contents:[
    "import React from 'react';import {createRoot} from 'react-dom/client'",
    "import {bindSession,useRead} from './src/liveApi.js'",
    "import './src/styles.css';import './src/salesDesk.css';import SkuPrice from './src/SkuPrice.jsx'",
    "bindSession('test-only');function Fixture(){",
    " const [paused,onPause]=React.useState(false)",
    " const {data,retry}=useRead('/api/sales-desk?view=retail',{auto:true,paused})",
    " return data&&<SkuPrice data={data} edit query={{q:''}} session={data.user} retry={retry} onPause={onPause}/>}",
    "createRoot(document.querySelector('main')).render(<Fixture/>)"
   ].join('\n')}})
 js=result.outputFiles.find(f=>f.path.endsWith('.js')).text
 css=result.outputFiles.find(f=>f.path.endsWith('.css')).text
 const mac='/Applications/Google Chrome.app/Contents/MacOS/Google Chrome'
 browser=await chromium.launch({executablePath:process.env.PLAYWRIGHT_CHROMIUM_EXECUTABLE_PATH||
    (!process.env.CI&&existsSync(mac)?mac:undefined)})
})
after(async()=>browser?.close())

async function fixture(t,config={}){
 const {width=390,role='admin',state='approved',enabled=true,write_enabled=true,priced=true,price=1600,username,signature}=config
 const p=await browser.newPage({viewport:{width,height:844},locale:'zh-CN',serviceWorkers:'block'})
 const calls=[],errors=[],reads=[]
 t.after(async()=>{
  const fit=await p.evaluate(()=>[document.documentElement,...document.querySelectorAll('main,section,article')].every(v=>v.scrollWidth<=v.clientWidth+1))
  await p.close()
  assert(fit,'Horizontal overflow')
  assert.deepEqual(errors,[])
 })
 p.setDefaultTimeout(3500)
 p.on('pageerror',e=>errors.push(e.message))
 const sync={id:71,state,internal:config.internal,price,key:signature,original:1199,requester:'销售财务',approver:'审批财务',can_arm:true}
 const row={key:'sku-version',price:priced?price:null,actor:'定价财务',note:'价目表 11',warehouses:3,
   history:[],detail:{skuId:'12001099887766',goodsName:'测试面膜',skuName:'三片',unitName:'盒',skuBarcode:'0001122337'},sync}
 if(config.upstream){
   row.remote_price=config.remote
   row.remote_issue=config.issue||''
   row.detail.displayUnit=config.unit
 }
 const data={upstream:config.upstream,version:18,source:{state:'ready',owner:'测试公司',end:'2026-12-01 18:45'},rights:{finance:true},
  user:{role,username},price_gateway:{enabled,write_enabled,reason:enabled?'':'未开通价目查询'},
  rows:[row],total:1,offset:0,priced:1,blocked:0,limit:20}
 await p.route('**/*',async route=>{
   const r=route.request()
   if(r.url()===base+'/')return route.fulfill({contentType:'text/html',body:'<!doctype html><meta charset=utf-8><main class="sales-desk"></main>'})
   if(r.headers()['x-csrf-token']!=='test-only')errors.push('CSRF missing')
   if(r.url()===url+'?view=retail'&&r.method()==='GET'){
     reads.push(sync.state)
     return route.fulfill({json:data})
   }
   if(r.url()!==url||r.method()!=='POST'){errors.push(r.url());return route.abort()}
   const req=r.postDataJSON()
   calls.push(req)
   if(config.reply)return config.reply(req,sync,route)
   if(req.action==='price_arm')return route.fulfill({json:{ok:true,token:'once',ttl:90}})
   if(req.action==='price_send')sync.state='queued'
   if(req.action==='price_check')sync.state='checking'
   if(req.action==='price_request')Object.assign(sync,{state:'reading',can_request:false})
   if(req.action==='price_approve')Object.assign(sync,{state:'approved',can_approve:false})
   if(req.action==='price_reject')Object.assign(sync,{state:'rejected',can_reject:false})
   return route.fulfill({json:{ok:true}})
 })
 await p.clock.install()
 await p.goto(base)
 await p.addStyleTag({content:css})
 await p.addScriptTag({content:js})
 await exact(p,'统一零售价')
 assert.equal(await button(p,'刷新调价状态').count(),0)
 assert.equal(await button(p,'刷新进度').count(),0)
 return {p,calls,reads,sync,sw:p.getByRole('switch').last()}
}
async function slide(p,fraction=1){
 const bar=await p.locator('.sp-track').boundingBox()
 const left=bar.x+24,y=bar.y+24
 await p.mouse.move(left,y)
 await p.mouse.down()
 await p.mouse.move(left+fraction*(bar.width-48),y,{steps:8})
 await p.mouse.up()
}
test('未配置时明示原因，开关关闭，未定价商品只能设置 ERP 售价',async t=>{
 const {p,sw,calls}=await fixture(t,{enabled:false,write_enabled:false,priced:false,state:'idle',width:320})
 await exact(p,'未开通价目查询')
 assert(await sw.isDisabled())
 assert.equal(await sw.getAttribute('aria-checked'),'false')
 assert.equal(await button(p,'发起调价审批').count(),0)
 await button(p,'设置售价').waitFor()
 assert.deepEqual(calls,[])
})
test('请求、批准、驳回与仅回读分别按授权触发，提交后重新读取',async t=>{
 for(const [state,verb,name] of [['idle','request','发起调价审批'],['pending','approve','通过审批'],
    ['pending','reject','驳回申请'],['review','check','仅重新回读']]){
   const {p,sync,calls,reads}=await fixture(t,{state,role:'finance'})
   sync['can_'+verb]=true
   await tick(p)
   if(verb==='check')await p.getByText('更多操作',{exact:true}).click()
   await button(p,name).click()
   await p.waitForFunction(()=>!!document.querySelector('.sp-sync'))
   await exact(p,({request:'正在读取原价',approve:'已批准 · 待回写',reject:'已驳回或撤回',check:'正在回读'})[verb])
   assert.deepEqual(calls,[{action:'price_'+verb,version:18,key:'sku-version',...(verb==='request'?{}:{request_id:71})}])
   assert.equal(reads.length,3)
 }
})
test('非管理员或写权限关闭时无法开启单次回写',async t=>{
 for(const conf of [{role:'finance',width:1280},{write_enabled:false}]){
  const {p,sw,calls}=await fixture(t,conf)
  assert(await sw.isDisabled())
  assert.equal(await p.locator('.sp-track').count(),0)
  assert.equal(await button(p,'修改售价').count(),0)
  assert.deepEqual(calls,[])
 }
})
test('手机滑至终点仅发送一次，排队和回读价格不一致均不能报成功',async t=>{
 const {p,sw,calls,reads,sync}=await fixture(t)
 assert.equal(await sw.getAttribute('aria-checked'),'false')
 await sw.click()
 await p.locator('.sp-track').waitFor()
 assert.equal(await sw.getAttribute('aria-checked'),'true')
 await p.locator('.sp-track').click({position:{x:180,y:24}})
 await slide(p,0.4)
 assert.equal(calls.length,1)
 await slide(p)
 await exact(p,'已排队')
 assert.deepEqual(calls.map(s=>s.action),['price_arm','price_send'])
 assert.deepEqual(calls[1],{action:'price_send',version:18,key:'sku-version',request_id:71,token:'once',confirmed:true})
 assert.deepEqual(reads,['approved','queued'])
 assert.equal(await p.locator('.sp-track').count(),0)
 assert.equal(await sw.count(),0)
 assert.equal(await p.getByText('已回读一致').count(),0)
 Object.assign(sync,{state:'verified',observed:1599})
 await tick(p)
 await exact(p,'需复核')
 sync.observed=1600
 await tick(p)
 await exact(p,'已回读一致')
 assert.deepEqual(reads,['approved','queued','verified','verified'])
 assert.equal(calls.length,2)
})
test('编辑、开启本次回写期间不替换表单，也不自动写入',async t=>{
 const edit=await fixture(t,{state:'idle'})
 await button(edit.p,'修改售价').click()
 const field=edit.p.getByLabel('统一零售价（元）')
 await field.fill('31.80')
 await field.blur()
 await tick(edit.p)
 assert.equal(await field.inputValue(),'31.80')
 assert.deepEqual(edit.reads,['idle'])
 assert.deepEqual(edit.calls,[])
 const {p,sw,calls,reads}=await fixture(t)
 await sw.click()
 await p.locator('.sp-track').waitFor()
 await tick(p)
 assert.equal(await sw.getAttribute('aria-checked'),'true')
 assert.deepEqual(reads,['approved'])
 assert.deepEqual(calls.map(req=>req.action),['price_arm'])
 await button(p,'取消回写').click()
 await p.waitForLoadState('networkidle')
 assert.deepEqual(calls.map(req=>req.action),['price_arm','price_disarm'])
})
test('取消、失焦或过期均清除单次授权',async t=>{
 const {p,sw,calls}=await fixture(t,{width:320})
 for(const mode of ['cancel','blur','expiry']){
   await sw.click()
   await p.locator('.sp-track').waitFor()
   if(mode==='cancel')await button(p,'取消回写').click()
   if(mode==='blur')await p.evaluate(()=>window.dispatchEvent(new Event('blur')))
   if(mode==='expiry')await p.clock.fastForward(92000)
   await p.locator('.sp-track').waitFor({state:'detached'})
   assert.equal(await sw.getAttribute('aria-checked'),'false')
 }
 await p.waitForLoadState('networkidle')
 assert.deepEqual(calls.map(r=>r.action),Array(3).fill(['price_arm','price_disarm']).flat())
})
test('键盘可分步确认，提交结果未知时先核对进度，禁止再滑一次',async t=>{
 const {p,sw,calls}=await fixture(t,{width:390,reply:(req,s,route)=>req.action==='price_send'?
       route.abort():route.fulfill({json:{ok:true,token:'tmp',ttl:90}})})
 await sw.press('Space')
 const thumb=p.getByRole('slider')
 await thumb.press('Enter')
 for(let n=0;n<3;n++)await thumb.press('ArrowRight')
 await thumb.press('Enter')
 assert.equal(calls.length,1)
 await thumb.press('ArrowRight')
 assert.equal(await thumb.getAttribute('aria-valuenow'),'100')
 await thumb.press('Enter')
 await p.getByRole('alert').waitFor()
 assert(await sw.isDisabled())
 assert.equal(await p.locator('.sp-track').count(),0)
 assert.deepEqual(calls.map(s=>s.action),['price_arm','price_send'])
 await button(p,'重试读取进度').click()
 await p.getByRole('alert').waitFor({state:'detached'})
 assert(await sw.isEnabled())
 assert.equal(await sw.getAttribute('aria-checked'),'false')
 assert.deepEqual(calls.map(s=>s.action),['price_arm','price_send'])
})

test('保留分且不自动取整，审批人可查看定价人，申请人可按原签名撤回',async t=>{
 const fine=await fixture(t,{price:1599})
 assert(await fine.sw.isDisabled())
 await exact(fine.p,'仅支持整元回写，ERP 保留原价不取整。')
 const {p,sync,calls}=await fixture(t,{username:'销售财务',signature:'original',state:'pending'})
 sync.can_reject=true
 await tick(p)
 await p.getByText('定价人 定价财务',{exact:false}).waitFor()
 await button(p,'撤回申请').click()
 await exact(p,'已驳回或撤回')
 assert.deepEqual(calls,[{version:18,action:'price_reject',request_id:71,key:'original'}])
})

test('吉客云只读参考价区分零、未定价、未匹配和不同计量单位，不触发写入',async t=>{
 const upstream={state:'ready',observed_at:'2026-12-17 10:00:00',matched:1,total:1}
 const options={upstream,width:320,state:'idle',enabled:false,write_enabled:false}
 const cases=[
  [{remote:0},'¥0.00 / 盒','ERP 高 ¥16.00'],
  [{remote:2205},'¥22.05 / 盒','ERP 低 ¥6.05'],
  [{remote:1600},'¥16.00 / 盒','价格一致'],
  [{remote:null,issue:'存在重复条码'},'— / 盒','存在重复条码，暂不比价'],
  [{remote:900,unit:'个'},'¥9.00 / 盒','计价单位需核对，暂不比价'],
  [{remote:500,priced:false},'¥5.00 / 盒','未设置'],
  [{remote:1000,upstream:{...upstream,state:'stale'}},'¥10.00 / 盒','参考价已过期，暂不比价'],
  [{remote:1000,upstream:{...upstream,state:'error'}},'— / 盒','参考价读取失败，暂不比价'],
  [{remote:null,upstream:{...upstream,state:'unavailable'}},'— / 盒','参考价暂不可用，暂不比价']
 ]
 for(const [params,expected,result] of cases){
   const {p,calls}=await fixture(t,{...options,...params})
   const card=p.locator('.sp-comparison')
   await exact(p,'采集于 '+upstream.observed_at)
   await exact(card,expected)
   await exact(card,result)
   if(params.priced===false){
     await button(p,'设置售价').click()
     assert.equal(await p.getByLabel('统一零售价（元）').inputValue(),'')
   }
   assert.deepEqual(calls,[])
 }
})

test('吉客云只读时财务按规格内部申请，复核人核准后没有可执行的回写',async t=>{
 const options={enabled:false,write_enabled:false,upstream:{state:'ready',observed_at:'2026-12-17 10:00:00',matched:1,total:1},remote:1199}
 for(const [state,action,label] of [['idle','review','发起内部审批'],['internal_pending','accept','通过内部审批']]){
  const {p,calls,sync}=await fixture(t,{...options,state,internal:{},reply:(req,s,route)=>{
    Object.assign(s,{state:action==='review'?'internal_pending':'internal_approved',internal:{},can_arm:false})
    return route.fulfill({json:{ok:true}})
  }})
  sync.internal={['can_'+action]:true}
  await tick(p)
  await button(p,label).click()
  await exact(p,action==='review'?'待内部审批':'内部已批准')
  assert.deepEqual(calls,[{action:'price_'+action,key:'sku-version',version:18,...(action==='review'?{original:1199}:{request_id:71})}])
  assert.equal(await p.getByRole('slider').count(),0)
  assert(await p.getByRole('switch').isDisabled())
 }
})
