// Optional integration run with jsdom 26 in NODE_PATH. Loads the built modules
// and talks to the real temporary ERP via WSGI. No traffic leaves this process tree.
import {createRequire} from 'node:module'
import {spawn,execFileSync} from 'node:child_process'
import {createInterface} from 'node:readline'
import {fileURLToPath,pathToFileURL} from 'node:url'
import {readFileSync} from 'node:fs'
import {resolve} from 'node:path'
import {setTimeout as wait} from 'node:timers/promises'
import assert from 'node:assert/strict'

const {JSDOM}=createRequire(import.meta.url)('jsdom')
const root=fileURLToPath(new URL('../../',import.meta.url))
const web=resolve(root,'ui-preview/web')
const server=spawn('python3',['-B','qa/p0_wsgi.py'],{cwd:root,stdio:['pipe','pipe','inherit']})
const pending=[]
const replies=createInterface({input:server.stdout})
replies.on('line',line=>pending.shift()?.(JSON.parse(line)))
const ask=data=>new Promise(resolve=>{pending.push(resolve);server.stdin.write(JSON.stringify(data)+'\n')})
const responses=[]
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
const find=(s,txt)=>Array.from(document.querySelectorAll(s)).find(e=>e.textContent.includes(txt))
const button=txt=>find('button',txt)
const inp=async(el,value)=>{
 const setter=Object.getOwnPropertyDescriptor(Object.getPrototypeOf(el),'value').set
 setter.call(el,value)
 el.dispatchEvent(new window.Event('input',{bubbles:true}))
 await wait(35)
}
const press=async(txt)=>{
 const b=await until(()=>{const x=button(txt);return x&&!x.disabled&&x},txt)
 b.click()
 await wait(55)
}
const close=async()=>{
 const x=query('dialog[open] .drawer-head button[aria-label="关闭"]')
 assert.ok(x)
 x.click()
 await until(()=>!query('dialog[open]'),'关闭抽屉')
}
const detail=async txt=>{
 const e=await until(()=>find('dialog summary',txt),txt)
 if(!e.parentElement.open)e.click()
 await wait(20)
 return e.parentElement
}
const upload=async(el,text)=>{
 Object.defineProperty(el,'files',{value:[new File(['\ufeff',text],'模拟客户价表.csv',{type:'text/csv'})],configurable:true})
 el.dispatchEvent(new window.Event('change',{bubbles:true}))
 await wait(60)
}
async function main(){
 const home=await ask({path:'/'})
 assert.equal(home.status,200)
 assert.equal(home.body,readFileSync(resolve(web,'index.html'),'utf8'))
 const {window:w}=new JSDOM(home.body,{url:'http://127.0.0.1:10180/',pretendToBeVisual:true})
 globalThis.window=w
 for(const k of ['document','navigator','location','history','localStorage','sessionStorage','HTMLElement','Element','SVGElement','CustomEvent','Event','MutationObserver','Node','getComputedStyle','requestAnimationFrame','cancelAnimationFrame','HTMLCanvasElement','HTMLInputElement','scrollY','self','CSS','HTMLDialogElement']){
    if(k in w)Object.defineProperty(globalThis,k,{value:w[k],configurable:true})
 }
 w.scrollTo=w.HTMLElement.prototype.scrollIntoView=()=>{}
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
   if(opts.body)responses.push([JSON.parse(opts.body).action,JSON.parse(r.body)])
   if(r.status>=400)errors.push([url.pathname,r.status,r.body.slice(0,130)])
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
 await until(()=>query('.daily-examples'),'工作台专项样表')
 const [price,ads,bank]=Array.from(document.querySelectorAll('.daily-examples textarea'),e=>e.value)
 assert.match(price,/SIM-0007/)
 await press('订单与价表')
 const pricePanel=await detail('客户价表核对')
 await upload(pricePanel.querySelector('input[type=file]'),price)
 const basis=await until(()=>pricePanel.querySelector('input[placeholder="合同编号或客户确认记录"]'),'填写定价依据')
 await inp(basis,'演练合同')
 for(const e of pricePanel.querySelectorAll('input[type=checkbox]'))if(!e.checked)e.click()
 await press('确认新增核价 2 行')
 await until(()=>pricePanel.textContent.includes('已新增并回查 2 行'),'双行核价后回查')
 await upload(pricePanel.querySelector('input[type=file]'),price)
 await until(()=>pricePanel.textContent.includes('已核 2 行'),'再次上传识别已核')
 console.log('通过 · 两笔订单核价后回查，再次上传未重复')
 await press('平台手续费')
 await until(()=>find('dialog strong','平台手续费核对'),'平台手续费核对')
 await press('查销售单')
 await press('SIM-0007')
 await detail('订单备注')
 const memo=await until(()=>query('textarea[aria-label="新增订单备注"]'),'订单备注')
 await inp(memo,'演练订单，先与客户核实发运时间')
 await press('添加备注')
 await until(()=>find('.order-notes article','先与客户核实发运时间'),'备注保存回读')
 await press('查销售单')
 await press('SIM-0006')
 await detail('订单备注')
 await until(()=>query('textarea[aria-label="新增订单备注"]'),'另一订单备注')
 assert.equal(query('.order-notes article'),null)
 const inDesk=async label=>{
   const el=await until(()=>Array.from(document.querySelectorAll('dialog[open] button')).find(e=>!e.disabled&&e.textContent.includes(label)),label)
   el.click()
   await wait(80)
 }
 await inDesk('开票池')
 await inDesk('待开票')
 await inDesk('检查开票资料')
 await until(()=>find('dialog [role="status"]','未提交开票'),'开票预检')
 console.log('通过 · 手续费查询、订单备注保存和隔离、开票预检')
 await close()
 await press('千川日报核对')
 const priority='有余额且有消耗优先'
 const firstAccount=()=>query('dialog .am-record .am-open')?.textContent||''
 await until(()=>firstAccount().includes('190000000000987652'),'单户余额和昨日消耗优先')
 assert.equal(find('dialog button',priority).getAttribute('aria-pressed'),'true')
 await inDesk(priority)
 await until(()=>firstAccount().includes('190000000000987650'),'关闭优先恢复监控顺序')
 await inDesk(priority)
 await until(()=>firstAccount().includes('190000000000987652'),'重新开启余额优先')
 assert.equal(document.querySelectorAll('dialog .am-record').length,3)
 console.log('通过 · 余额预警默认置顶、恢复原序和重新开启均保留全部账户')
 const monthly=await detail('按回款主体和品牌核对千川月表')
 const file=monthly.querySelector('input[type=file]')
 const book=execFileSync('python3',['-B','-c', "from test_qc_workbook import make,monthly;print(make(('六月',monthly(),'visible'),('七月',monthly(7),'visible')))"],{cwd:root})
 Object.defineProperty(file,'files',{value:[new File([Buffer.from(book.toString().trim(),'base64')],'测试.xlsx')]})
 file.dispatchEvent(new w.Event('change',{bubbles:true}))
 await until(()=>monthly.textContent.includes('已核对 2 个月'),'月表工作簿核对')
 await press('清空月表')
 const pasted=process.argv.includes('--sheet')?readFileSync(0,'utf8'):'回款主体\t品牌\t总计\t日均消耗\t消耗差\t6/18/26\t6/18/26\nA\tB\t50\t25\t0\t25\t25'
 await inp(monthly.querySelector('textarea'),pasted)
 await press('核对月表')
 await until(()=>monthly.textContent.includes('同一日期出现多列'),'重复日期拦截')
 console.log('通过 · 两张 XLSX 工作表、粘贴和重复日期拦截', monthly.querySelector('[role=status]')?.textContent)
 if(process.argv.includes('--sheet')){
    console.log('月表汇总',Array.from(monthly.querySelectorAll('table[aria-label="月度消耗核对"] tr'),r=>Array.from(r.cells,c=>c.textContent).join('/')).join(' | '))
 }
 await press('清空月表')
 const qc=await detail('逐户核对千川日报')
 await inp(qc.querySelector('textarea'),ads)
 await press('核对逐户差异')
 const consent=await until(()=>qc.querySelector('input[type=checkbox]'),'确认赠款')
 consent.click()
 await press('确认补录 3 户并回查')
 await until(()=>responses.some(([a])=>a==='batch'),'千川补录')
 await until(()=>query('dialog').textContent.includes('已回查 3 户方舟资料'),'确认补录回查')
 console.log('通过 · 昨日千川三个账户分项已补录并回查')
 await close()
 await press('发票与回款')
 const bp=await detail('银行流水逐笔核对')
 await inp(bp.querySelector('textarea'),bank)
 await press('核对银行流水')
 await until(()=>bp.textContent.includes('核对一致 1 /'),'回款对平')
 await inp(bp.querySelector('textarea'),bank.replace('78.00','77.00'))
 await press('核对银行流水')
 await until(()=>bp.textContent.includes('核对一致 0 /'),'回款异常')
 console.log('通过 · 原始流水 78 元核对一致，77 元提示差异')
 await close()
 await press('员工与飞书')
 const staff=await detail('飞书推送检查')
 console.log('通过 · '+staff.textContent.slice(0,90))
 await close()
 await press('吉客云续采')
 const sync=await detail('吉客云续采预检')
 assert.equal(sync.querySelectorAll('.renewal-item').length,5)
 for(const item of sync.querySelectorAll('input[type=checkbox]'))item.click()
 const expiry=new Date(Date.now()+70*86400000).toISOString().slice(0,10)
 await inp(sync.querySelector('input[type=date]'),expiry)
 await until(()=>sync.textContent.includes('已核对 5 组参数'),'生成五组续采参数')
 console.log('通过 · 续采预检 5 个来源')
 await close()
 await press('客户与广告')
 await until(()=>query('.ax-list tbody tr')?.textContent.includes('有间好物'),'客户清单按实际账户置顶')
 await press('投放账户')
 const firstId=()=>query('.ax-list .account-link small')?.textContent
 await until(()=>firstId()==='190000000000987652','投放账户置顶')
 await press(priority)
 await until(()=>firstId()!=='190000000000987652','恢复原始账户顺序')
 await press('余额预警与报表')
 await until(()=>find('dialog button',priority)?.getAttribute('aria-pressed')==='false','弹窗同步排序偏好')
 await inDesk(priority)
 await close()
 await until(()=>firstId()==='190000000000987652','列表同步排序偏好')
 assert.equal(document.querySelectorAll('.ax-list .account-link').length,3)
 console.log('通过 · 客户清单、投放账户与余额预警之间共享排序开关')
 await press('分销')
 await press('订单明细')
 const orderSelect=()=>query('select[aria-label^="下游开票需求 SIM-0007 "]')
 const retail=await until(()=>orderSelect()&&!orderSelect().disabled&&orderSelect(),'销售单开票需求')
 const chooseNeed=async(item,value)=>{
   Object.getOwnPropertyDescriptor(Object.getPrototypeOf(item),'value').set.call(item,value)
   item.dispatchEvent(new w.Event('change',{bubbles:true}))
   await until(()=>orderSelect()?.value===value&&!orderSelect().disabled,'保存开票需求 '+value)
 }
 await chooseNeed(retail,'none')
 const saleRow=()=>orderSelect()?.closest('tr')
 await until(()=>saleRow()?.textContent.includes('不进入开票池'),'无需开票不入池')
 const rowAction=txt=>Array.from(saleRow().querySelectorAll('button')).find(e=>e.textContent.includes(txt))
 assert.ok(!rowAction('申请开票'))
 rowAction('登记进项').click()
 const entry=await until(()=>query('dialog form.incoming-form'),'独立进项')
 const ticket=k=>Array.from(entry.querySelectorAll('label')).find(el=>el.textContent.includes(k)).querySelector('input')
 await inp(ticket('供方名称'),'模拟供方')
 await inp(ticket('进项票号'),'IN-DEMO-0007')
 await inp(ticket('进项票面品名'),'模拟原厂另一品名')
 await inp(ticket('品名核对依据'),'合同货号一致')
 const numberIn=el=>el.placeholder.replace(/[^0-9.]/g,'')
 await inp(ticket('票面数量'),numberIn(ticket('票面数量')))
 await inp(ticket('本行票面金额'),numberIn(ticket('本行票面金额')))
 ticket('已核实供方发票').click()
 await press('保存进项票')
 await until(()=>find('dialog .incoming-record','IN-DEMO-0007'),'独立进项回读')
 await close()
 await until(()=>rowAction('异名已审核'),'原厂异名确认后回显')
 assert.equal(orderSelect().value,'none')
 rowAction('异名已审核').click()
 await until(()=>find('dialog','模拟原厂另一品名'),'打开品名对照')
 await close()
 console.log('通过 · 零售无需开票独立登记进项，异名核对与销售单回读')
 assert.deepEqual(errors,[])
 w.close()
}
try{await main();server.stdin.end();await wait(150);process.exit(0)}
catch(e){
 console.error(String(e),e.stack?.slice(0,300),errors)
 console.error(globalThis.document?.querySelector('dialog')?.textContent.slice(0,950)||globalThis.document?.body.textContent.slice(0,200))
 server.stdin.end()
 await wait(150)
 process.exit(1)
}
