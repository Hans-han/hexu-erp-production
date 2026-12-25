// With the private order and inventory snapshots, run node qa/full_ledger_ui.mjs. Loads the built modules
// and talks to the real temporary ERP via WSGI. No traffic leaves this process tree.
import {features} from '../ui-preview/src/localModules.js'
import {createRequire} from 'node:module'
import {spawn} from 'node:child_process'
import {createInterface} from 'node:readline'
import {pathToFileURL} from 'node:url'
import {readFileSync} from 'node:fs'
import {resolve} from 'node:path'
import {setTimeout as wait} from 'node:timers/promises'
import assert from 'node:assert/strict'

const {JSDOM}=createRequire(resolve(process.cwd(),'ui-preview/package.json'))('jsdom')
const root=process.cwd()
const web=resolve(root,'ui-preview/web')
const server=spawn('python3',['-B','-c',`import sys,json
from unittest.mock import patch
from qa.local_jky_erp import workspace,local_app,FULL_USER as USER
from qa import local_jky_erp as runner
if ${process.argv.includes('--suite')?'True':'False'}:
 for name in ['orders-month.sqlite3','orders-export.sqlite3','orders-recent.sqlite3']:
  if (runner.ROOT/'data'/'jky-private'/name).is_file():
   runner.ORDER_FILE=name
   break
from qa.p0_wsgi import TestClient
with workspace(full=True) as pw:
 import server
 with patch.object(server,'application',local_app(10180,full=True)):
  c=TestClient()
  c.call('/api/login',dict(username=USER,password=pw))
  for req in sys.stdin:
   data=json.loads(req)
   assert data.get('method','GET')=='GET' or data['path'] in ('/api/local-archive','/api/local-book')
   print(json.dumps(c.request(**data)),flush=True)`],{cwd:root,stdio:['pipe','pipe','ignore']})
const pending=[]
const replies=createInterface({input:server.stdout})
replies.on('line',line=>pending.shift()?.(JSON.parse(line)))
const ask=data=>new Promise((resolve,reject)=>{
 const timer=setTimeout(()=>reject(Error('本机接口未返回结果')),10000)
 pending.push(result=>{clearTimeout(timer);resolve(result)})
 server.stdin.write(JSON.stringify(data)+'\n')
})
const reads=[]
const errors=[]
const until=async(fn,label)=>{
 for(let i=0;i<220;i++){
   const t=fn()
   if(t)return t
   await wait(25)
 }
 throw Error('缺少预期结果 '+label)
}
const query=s=>document.querySelector(s)
async function main(){
 const home=await ask({path:'/api/ui-preview/'})
 assert.equal(home.status,200)
 assert.equal(home.body,readFileSync(resolve(web,'index.html'),'utf8'))
 const {window:w}=new JSDOM(home.body,{url:'http://127.0.0.1:10180/api/ui-preview/#home',pretendToBeVisual:true})
 globalThis.window=w
 for(const k of ['document','navigator','location','history','localStorage','sessionStorage','HTMLElement','Element','SVGElement','CustomEvent','Event','MutationObserver','Node','getComputedStyle','requestAnimationFrame','cancelAnimationFrame','HTMLCanvasElement','HTMLInputElement','FormData','scrollY','self','CSS','HTMLDialogElement']){
    if(k in w)Object.defineProperty(globalThis,k,{value:w[k],configurable:true})
 }
 w.scrollTo=w.HTMLElement.prototype.scrollIntoView=()=>{}
 w.confirm=message=>{errors.push('出现意外确认框 '+message);return false}
 w.HTMLDialogElement.prototype.showModal=function(){this.open=true}
 w.HTMLDialogElement.prototype.close=function(){this.open=false}
 w.matchMedia=globalThis.matchMedia=()=>({matches:false,addEventListener(){},removeEventListener(){}})
 w.ResizeObserver=globalThis.ResizeObserver=class{observe(){}unobserve(){}disconnect(){}}
 w.HTMLCanvasElement.prototype.getContext=()=>null
 w.addEventListener('error',event=>errors.push(event.message))
 const fetch=async(path,opts={})=>{
   const url=new URL(path,w.location)
   assert.equal(url.origin,w.location.origin)
   if(url.pathname.startsWith('/api/ui-preview/assets/'))return new Response(readFileSync(resolve(web,url.pathname.slice(16))))
   const r=await ask({path:url.pathname+url.search,method:opts.method||'GET',body:opts.body||'',headers:opts.headers})
   if(!opts.body)reads.push(url.pathname+url.search)
   if(r.status>=400)errors.push([url.pathname,r.status,'请求异常'])
   return new Response(r.body,{status:r.status,headers:{'Content-Type':r.type}})
 }
 w.fetch=globalThis.fetch=fetch
 new MutationObserver(changes=>changes.forEach(change=>change.addedNodes.forEach(e=>{
   if(e.tagName==='LINK'&&e.rel==='stylesheet'){
     const file=e.getAttribute('href').split('/').pop()
     assert.ok(readFileSync(resolve(web,'assets',file)).length)
     e.dispatchEvent(new w.Event('load'))
   }
 }))).observe(document.head,{childList:true})
 const script=query('script[type=module]').getAttribute('src').split('/').pop()
 await import(pathToFileURL(resolve(web,'assets',script)))

 const click=async(label,root='main')=>{
   const b=await until(()=>Array.from(document.querySelectorAll(root+' button')).find(e=>e.textContent.trim()===label&&!e.disabled&&!e.closest('[hidden]')),label)
   b.click()
   await wait(120)
 }
 const rail=label=>click(label,'aside.rail')
 const smoke=async(label)=>{
   await wait(250)
   const issues=[...document.querySelectorAll('main [role=alert],dialog[open] [role=alert]')].filter(x=>x.textContent.trim())
   console.log(label,'告警数',issues.length)
   assert.equal(issues.length,0,label)
   if(document.body.textContent.includes('无权访问该数据'))throw Error('denied')
 }
 await until(()=>query('.wb-queue tbody tr'),'完整工作台')
 await smoke('首页')
 assert.equal(document.querySelectorAll('.wb-metric').length,4)
 if(process.argv.includes('--suite')){
   await rail('仓储物流')
   await until(()=>query('.lw-table tbody tr'),'物流任务')
   await smoke('物流列表')
   const audit=Array.from(document.querySelectorAll('.lw-facets button')).find(b=>b.textContent.includes('审核中'))
   assert.ok(audit)
   audit.click()
   await until(()=>query('.lw-results[aria-busy=false]'),'审核状态')
   for(const f of features){
     await rail('全部模块')
     await click(f.label,'.hx-mgroup')
     await until(()=>query('.hx-suite > :not(.hx-trail)')&&w.location.hash==='#local-'+f.id,f.id)
     await until(()=>!/(正在查询|正在打开|正在汇总|正在读取|正在加载)/.test(query('main').textContent),f.id+'数据')
     // The server lives in a disposable ledger: test actual form saves and reads after remounts.
     if(f.id==='ops-plan'){
       await click('新增计划')
       const form=await until(()=>query('dialog form.lop-fields'),'计划表单')
       form.elements.title.value='核对库存示例'
       form.elements.day.value='2026-12-24'
       await click('保存本地计划','dialog')
       await until(()=>query('.lop-drafts')?.textContent.includes('核对库存示例'),'计划落库')
     }
     if(f.id==='ops-tasks')await until(()=>query('.lop-drafts')?.textContent.includes('核对库存示例'),'待办读回计划')
     if(f.id==='incoming'){
       await click('新建进款单')
       const form=await until(()=>query('dialog form.la-editor'),'进款表单')
       form.elements.party.value='脱机测试主体'
       form.elements.ref.value='T-20261224'
       form.elements.amount.value='12.35'
       await click('保存草稿','dialog')
       await until(()=>query('main tbody')?.textContent.includes('T-20261224'),'进款落库')
       await click('认领收款')
       const receipt=await until(()=>query('dialog form.la-editor'),'分配进款')
       receipt.elements.ref.value='S-20261224'
       receipt.elements.order.value='ORDER-TEST'
       receipt.elements.amount.value='4.55'
       await click('保存草稿','dialog')
       await until(()=>query('main tbody')?.textContent.includes('7.80'),'可分配余额')
     }
     if(f.id==='receipts')await until(()=>query('main')?.textContent.includes('S-20261224'),'收款单读回')
     await smoke(f.label)
   }
   await rail('全部模块')
   await click('管理模块','dialog')
   const sw=query('dialog [role=switch]')
   assert.ok(sw.checked)
   sw.click()
   await until(()=>!sw.checked&&!sw.disabled,'关闭一个入口')
   await click('完成','dialog')
   assert.ok(![...document.querySelectorAll('dialog .hx-mgroup button')].some(b=>b.textContent==='产品管理'))
   await click('管理模块','dialog')
   await click('全部启用','dialog')
   await until(()=>query('dialog [role=switch]').checked,'恢复模块')
   assert.deepEqual(errors,[])
   console.log('已验证',features.length,'个页面与独立启停')
   w.close()
   return
 }
 await click('商品与库存')
 await until(()=>query('main [aria-label="搜索库存"]'),'库存筛选')
 await smoke('库存')
 await rail('工作台')
 await click('财务总览')
 await until(()=>query('.wb-finance tbody tr'),'订单财务进度')
 await smoke('财务')
 assert.equal(w.location.pathname+w.location.hash,'/api/ui-preview/#finance')
 assert.equal(document.querySelectorAll('.wb-metric').length,4)
 await click('财务审批与月结')
 await until(()=>query('dialog[open] .fr-card')||query('dialog[open] .tabs'),'财务审批与月结')
 await smoke('财务审批与月结')
 query('dialog[open] .drawer-head button[aria-label="关闭"]').click()
 for(const k of ['客户应收','品牌应付','客户资金','财务总览']){await click(k);await smoke(k)}
 for(const k of ['应收确认','未核销账单','销售对账表','开票品名对应','批量开票','开票池','去核价']){
   await click(k)
   await smoke(k)
   await rail('财务')
   await until(()=>query('.wb-finance tbody tr'),'返回财务总览')
 }
 for(const k of ['客户与广告','分销','校准维护','资料空间','业务助手','飞书日报','账号管理','设置','工作台']){
   await rail(k)
   await smoke(k)
 }
 assert.deepEqual(errors,[])
 w.close()
}
const exited=new Promise(done=>server.on('close',done))
try{await main();server.stdin.end();assert.equal(await exited,0);process.exit(0)}
catch(e){
 console.error(e.name,e.message.slice(0,50),errors.map(x=>Array.isArray(x)?x.slice(0,2):'渲染错误'),reads.map(r=>r.split('?')[0]).slice(-8))
 server.stdin.end();await exited;process.exit(1)
}
