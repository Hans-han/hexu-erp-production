// Run only with a dedicated acceptance ledger. No writes outside of local query history.
import {JSDOM} from 'jsdom'
import {readFileSync} from 'node:fs'
import {setTimeout as wait} from 'node:timers/promises'
import assert from 'node:assert/strict'
const {url,user,pass}=JSON.parse(readFileSync(0,'utf8'))
assert.match(url,/^http:\/\/127\.0\.0\.1:\d+$/)
const login=await fetch(url+'/api/login',{method:'POST',headers:{Origin:url,'Content-Type':'application/json'},body:JSON.stringify({username:user,password:pass})})
assert.equal(login.status,200)
const cookie=login.headers.get('set-cookie').split(';')[0]
assert.ok(cookie.startsWith('hexu_acceptance_'))
const raw=globalThis.fetch
const web=new URL('../web-acceptance/',import.meta.url)
const {window:w}=new JSDOM(readFileSync(new URL('index.html',web),'utf8'),{url:url+'/api/ui-preview/',pretendToBeVisual:true})
globalThis.window=w
for(const k of ['document','navigator','location','history','localStorage','sessionStorage','HTMLElement','Element','SVGElement','CustomEvent','Event','MutationObserver','Node','getComputedStyle','requestAnimationFrame','cancelAnimationFrame','HTMLCanvasElement','HTMLInputElement','scrollY','self','CSS','HTMLDialogElement']){
 if(k in w)Object.defineProperty(globalThis,k,{value:w[k],configurable:true})
}
w.innerWidth=1440
w.scrollTo=w.HTMLElement.prototype.scrollIntoView=()=>{}
w.HTMLDialogElement.prototype.showModal=function(){this.open=true}
w.HTMLDialogElement.prototype.close=function(){this.open=false}
w.matchMedia=globalThis.matchMedia=()=>({matches:false,addEventListener(){},removeEventListener(){}})
w.ResizeObserver=globalThis.ResizeObserver=class{observe(){}unobserve(){}disconnect(){}}
w.HTMLCanvasElement.prototype.getContext=()=>null
w.fetch=globalThis.fetch=async(path,opts={})=>{
 const u=new URL(path,w.location)
 assert.equal(u.origin,url)
 const headers=new Headers(opts.headers)
 headers.set('Cookie',cookie);headers.set('Origin',url)
 const r=await raw(u,{...opts,headers,redirect:'error'})
 if(!r.ok)console.log('http',r.status,u.pathname)
 return r
}
new MutationObserver(ms=>ms.forEach(m=>m.addedNodes.forEach(e=>{if(e.tagName==='LINK'&&e.rel==='stylesheet')e.dispatchEvent(new w.Event('load'))}))).observe(document.head,{childList:true})
const $=sel=>document.querySelector(sel)
const all=sel=>[...document.querySelectorAll(sel)]
async function until(fn,name){
 for(let n=0;n<210;n++){const result=fn();if(result)return result;await wait(70)}
 throw Error('timeout '+name+' '+all('.hx-side .ea-alert,.ac-stage [role=alert]').map(e=>e.textContent.slice(0,85)).join())
}
const click=async sel=>{(await until(()=>$(sel),sel)).click();await wait(100)}
async function ask(q){
 const input=$('.hx-side [aria-label="Agent 问题"]')
 const start=performance.now()
 Object.getOwnPropertyDescriptor(w.HTMLInputElement.prototype,'value').set.call(input,q)
 input.dispatchEvent(new w.Event('input',{bubbles:true}));await wait(30)
 input.form.dispatchEvent(new w.Event('submit',{bubbles:true,cancelable:true}))
 await until(()=>$('.hx-side .ea-alert')||all('.hx-side .ea-question').at(-1)?.textContent===q,'question')
 if($('.hx-side .ea-alert'))throw Error($('.hx-side .ea-alert').textContent.slice(0,90))
 console.log(q,Math.round(performance.now()-start),'ms to reply')
}
await import(new URL('assets/'+$('script[type=module]').src.split('/').pop(),web))
await click('[aria-label="AI 侧栏"]')
await until(()=>$('.hx-side .ea-entry'),'chat')
await ask('功能目录')
console.log('actions',all('.ac-action-list button').length)
assert.ok(all('.ac-action-list button').length>5)
await ask('今天千川消耗前十，首发和优质素材占比')
await until(()=>$('.ac-ad .ac-stats'),'ad board')
await wait(350)
console.log('ranked',all('.ac-ranking button').length,'reference',!!$('.am-reference'),'verified',all('.ac-stats strong').at(-1)?.textContent)
assert.ok(all('.ac-ranking button').length)
await until(()=>$('.ac-collection'),'coverage')
let downloaded=false
w.HTMLAnchorElement.prototype.click=function(){
 if(this.download.endsWith('.xlsx')&&this.href.startsWith('blob:'))downloaded=true
}
await ask('把这批下载 Excel')
const download=await until(()=>all('.ac-ad button').find(b=>b.textContent.includes('下载排行')),'export link')
download.click()
await until(()=>downloaded||download.parentNode?.querySelector('[role=status]'),'Excel download')
assert.ok(downloaded,download.parentNode?.querySelector('[role=status]')?.textContent.slice(0,40))
await ask('每天早上九点半发给我')
await until(()=>$('.ac-proposal')?.textContent.includes('09:30'),'ad schedule')
assert.ok($('.ac-proposal').textContent.includes('未保存或发送'))
await ask('昨天公司经营得怎么样')
await until(()=>$('.ac-owner .ac-actions button'),'cockpit')
console.log('owner tasks',all('.ac-actions button').length)
if($('.ac-owner .ac-warning button')){
 await click('.ac-owner .ac-warning button')
 await until(()=>all('.ac-owner .ac-actions button').length>3,'historical cockpit')
 console.log('historical tasks',all('.ac-owner .ac-actions button').length)
}
await ask('已完成订单按品牌销售额做表格')
const chartTab=async label=>(await until(()=>all('.br-card .br-tabs button').find(b=>b.textContent===label),label)).click()
await chartTab('热力图')
await until(()=>$('.br-heat button'),'heatmap')
w.innerWidth=1060;w.dispatchEvent(new w.Event('resize'))
await until(()=>$('.hx-side .br-heat button'),'narrow heatmap')
w.innerWidth=1440;w.dispatchEvent(new w.Event('resize'))
await until(()=>$('#assistant-board .br-heat button'),'wide heatmap')
await chartTab('表格')
await click('.ac-row-link')
await until(()=>$('.ac-batch'),'drilled table')
console.log('detail pagination',all('#assistant-board tbody tr').length)
await click('.ac-batch button')
await until(()=>$('.ac-stage .ab-list'),'selection')
console.log('batch',all('.ac-stage .ab-list article').length)
await click('.ac-title button:last-child')
await ask('每天早上九点半发给我')
const clock=await until(()=>$('.ac-stage input[type=time]'),'schedule')
assert.equal(clock.value,'09:30')
await ask('打开资料空间')
await until(()=>/archive|materials/.test(location.hash),'archive')
console.log('archive',location.hash)
process.exit(0)
