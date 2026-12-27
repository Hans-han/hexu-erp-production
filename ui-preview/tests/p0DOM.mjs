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
const shared=process.argv.includes('--preview')
const server=spawn('python3',['-B','qa/p0_wsgi.py',...(shared?['--preview']:[]),...(process.argv.includes('--sales-flow')?['--sales']:[])],{cwd:root,stdio:['pipe','pipe','inherit']})
const pending=[]
const replies=createInterface({input:server.stdout})
replies.on('line',line=>pending.shift()?.(JSON.parse(line)))
const ask=data=>new Promise(resolve=>{pending.push(resolve);server.stdin.write(JSON.stringify(data)+'\n')})
const responses=[],reads=[],invoiceTokens=[]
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
const page='main [data-workspace-page]'
const close=async()=>{
 const dialog=query('dialog[open]')
 if(dialog){
   const x=dialog.querySelector('.drawer-head button[aria-label="关闭"]')
   assert.ok(x,'单据详情有关闭按钮')
   x.click()
   await until(()=>!dialog.open||!dialog.isConnected,'关闭单据详情')
   return
 }
 const current=query(page)
 const back=current?.querySelector('.workspace-head button[aria-label="返回上一页"]')
 assert.ok(back&&!back.disabled,'工作区提供返回上一页')
 const label=current.getAttribute('aria-label')
 back.click()
 await until(()=>!current.isConnected||current.getAttribute('aria-label')!==label,'工作区返回 '+label)
}
const detail=async txt=>{
 const e=await until(()=>find(page+' summary',txt),txt)
 if(!e.parentElement.open)e.click()
 await wait(20)
 return e.parentElement
}
async function expectPage(label,title){
 const current=await until(()=>query(page+'[aria-label="'+title+'"]'),title+' 位于主界面')
 assert.deepEqual([...document.querySelectorAll('aside.rail [aria-current="page"]')].map(b=>b.textContent.trim()),[label])
 assert.equal(query('aside.rail details'),null,'侧栏不需要次级展开菜单')
 assert.equal(query('dialog[open]'),null,title+' 不应打开弹窗')
 assert.equal(document.querySelectorAll(page).length,1)
 assert.equal(current.querySelector('.workspace-head h1')?.textContent.trim(),title)
 assert.ok(current.querySelector('.drawer-body'))
 assert.equal(query('main .daily-checks'),null,'主界面不叠加工作台')
}
async function navPage(label,title){
 const named=selector=>[...document.querySelectorAll(selector+' button')].find(b=>b.textContent.trim()===label)
 let item=named('aside.rail')
 if(!item){
  find('aside.rail button','更多功能').click()
  item=await until(()=>named('#search-results'),label)
 }
 assert.ok(!item.disabled&&!item.closest('[hidden],[inert]'),'主导航可操作 '+label)
 item.click()
 await expectPage(label,title)
}
async function homeTool(label){
 const tools=await until(()=>query('#home-tools'),'工作台更多操作')
 if(tools.hidden)await press('更多操作')
 assert.equal(tools.hidden,false)
 const action=[...tools.querySelectorAll('button')].find(b=>b.textContent.trim()===label)
 assert.ok(action&&!action.disabled,label)
 action.click()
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
   if(opts.body){
     const body=JSON.parse(opts.body)
     if(['invoice_need','incoming_draft','incoming_draft_clear'].includes(body.action))invoiceTokens.push(body.invoice_token)
     responses.push([body.action,JSON.parse(r.body)])
   }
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
 if(process.argv.includes('--sales-flow')){
   const {salesJourney}=await import('./salesJourney.mjs')
   await salesJourney({w,query,find,inp,press,until,wait,close,responses,reads})
   assert.deepEqual(errors,[])
   w.close()
   return
 }
 if(process.argv.includes('--names')){
   const {namesJourney}=await import('./namesJourney.mjs')
   await namesJourney({w,query,find,inp,press,until,wait,close,responses,root})
   assert.deepEqual(errors,[])
   w.close()
   return
 }
 if(process.argv.includes('--journey')){
   const {workflowJourney}=await import('./workflowJourney.mjs')
   await workflowJourney({w,query,find,inp,press,until,wait,close,responses,bank,reads})
   assert.deepEqual(errors,[])
   w.close()
   return
 }
 if(shared){
   await navPage('账号管理','员工账号')
   await until(()=>find('main [data-workspace-page]','统一管理员模式')&&find('main [data-workspace-page] article','preview'),'共享管理员的账号管理')
   assert.ok(find('main [data-workspace-page] article','preview').textContent.includes('管理员'))
   await close()
   await press('分销')
   await press('订单明细')
   const select=()=>query('select[aria-label^="下游开票需求 SIM-0007 "]')
   const target=await until(()=>select()&&!select().disabled&&select(),'未核价行的开票需求')
   const setSelect=async(el,value)=>{
     Object.getOwnPropertyDescriptor(Object.getPrototypeOf(el),'value').set.call(el,value)
     el.dispatchEvent(new w.Event('change',{bubbles:true}))
     await wait(35)
   }
   await setSelect(target,'none')
   await until(()=>select()?.value==='none'&&!select().disabled,'未核价免票回读')
   const filter=()=>query('select[aria-label="本页开票需求"]')
   await setSelect(filter(),'下游需求-无需开票')
   await until(()=>document.querySelectorAll('select[aria-label^="下游开票需求 "]').length===1,'免票筛选')
   await press('清空筛选')
   await until(()=>document.querySelectorAll('select[aria-label^="下游开票需求 "]').length>1,'恢复全部行')
   const tr=select().closest('tr')
   assert.ok(!tr.textContent.includes('登记进项'))
   const priceRow=()=>find('.sw-price tr','SIM-0007')
   const upstream=()=>query('select[aria-label="本页进项和品名"]')
   const openIncoming=async label=>{
     const action=await until(()=>[...(priceRow()?.querySelectorAll('button')||[])].find(e=>e.textContent===label&&!e.disabled),label)
     action.click()
   }
   await setSelect(filter(),'下游需求-无需开票')
   await press('校准维护')
   await until(()=>priceRow()?.textContent.includes('先录进项')&&find('[aria-label="核价范围"] button[aria-pressed="true"]','待复核'),'优先列出待复核行')
   // This flow checks that the selected invoice facet survives pricing and receipt.
   await press('全部订单')
   await openIncoming('先录进项')
   const input=k=>Array.from(document.querySelectorAll('dialog.sales-desk[open] label')).find(l=>l.firstChild?.textContent===k)?.querySelector('input')
   await until(()=>input('供方名称'),'未核价即可录票')
   assert.equal(query('dialog.sales-desk[open] form.incoming-form input[type=checkbox]'),null)
   for(const [name,value] of [['供方名称','本地演练供方'],['进项票号','0007-IN'],['进项票面品名','氨基酸洁面乳'],['票面数量（件）','3'],['本行票面金额（元）','48']])
     await inp(input(name),value)
   await press('保存进项草稿')
   await until(()=>find('dialog.sales-desk[open] button','继续核价')&&input('进项票号')?.value==='0007-IN','暂存回读')
   await close()
   await until(()=>priceRow()?.textContent.includes('查看草稿'),'回到列表定位草稿')
   assert.equal(upstream().value,'','销售筛选不应带入进项')
   await setSelect(upstream(),'上游进项票-进项草稿')
   await until(()=>document.querySelectorAll('.sw-price tbody tr').length===1,'只看进项草稿')
   await openIncoming('查看草稿')
   await until(()=>input('进项票号')?.value==='0007-IN','重新打开草稿')
   assert.equal(input('本行票面金额（元）').value,'48.00')
   await press('继续核价')
   await until(()=>find('dialog.sales-desk[open] button','保存核价，继续登记进项'),'进入供货价核对')
   for(const [name,value] of [['下游客户','青禾优选'],['品牌','素植研社'],['销售平台','店铺直销'],['采购价','16'],['销售价','26'],['行运费（元）','0'],['行包装费（元）','0'],['其他内部成本（元）','0'],['备注','模拟合同已核对']]){
     assert.ok(input(name),name)
     await inp(input(name),value)
   }
   await press('进项与品名')
   await until(()=>input('进项票号')?.value==='0007-IN','跳回进项草稿')
   await press('继续核价')
   await until(()=>input('采购价')?.value==='16','同一处理页来回核对不丢已填价格')
   assert.match(find('dialog.sales-desk[open]','供货单价 × 3').textContent,/供货单价 × 3 = [^，]*48\.00/)
   assert.match(find('dialog.sales-desk[open]','对下销售单价 × 3').textContent,/对下销售单价 × 3 = [^，]*78\.00/)
   await press('保存核价，继续登记进项')
   await until(()=>query('dialog.sales-desk[open] form.incoming-form'),'核价后同一笔订单进入进项登记')
   assert.ok(find('dialog.sales-desk[open]','下游无需开票'))
   assert.equal(input('进项票号').value,'0007-IN')
   const check=query('dialog.sales-desk[open] form.incoming-form input[type=checkbox]')
   assert.ok(check&&!check.disabled&&!check.checked)
   await inp(input('本行票面金额（元）'),'47')
   assert.ok(check.disabled&&find('dialog.sales-desk[open]','本行票面金额应与供货额'))
   await inp(input('本行票面金额（元）'),'48')
   check.click()
   await press('保存进项票')
   await until(()=>find('dialog.sales-desk[open]','更正进项票'),'正式登记成功')
   assert.deepEqual(responses.map(r=>r[0]),['invoice_need','incoming_draft','line','incoming_invoice'])
   assert.match(invoiceTokens[0],/^[0-9a-f]{64}$/)
   assert.deepEqual(invoiceTokens,[invoiceTokens[0],invoiceTokens[0]],'票种与进项草稿沿用同一订单身份')
   await close()
   await until(()=>upstream()?.value==='上游进项票-进项草稿','进项登记返回保留筛选')
   await press('清空筛选')
   await until(()=>priceRow()?.textContent.includes('查看进项'),'核价后已收票')
   await press('分销')
   await until(()=>select()?.value==='none','核价及收票后保留免票')
   assert.deepEqual(errors,[])
   console.log('通过 · preview 管理账号、免票筛选、核价前暂存进项、重开定位、核对两端金额、手动确认收票，未提交销项申请')
   w.close()
   return
 }
 await navPage('账号管理','员工账号')
 await navPage('业务助手','业务助手')
 await navPage('飞书日报','我的飞书')
 assert.equal(query(page+' [aria-label="助手功能"]'),null,'直接查看飞书时不展示无关的业务助手选项')
 await navPage('设置','账号与数据')
 w.history.back()
 await expectPage('飞书日报','我的飞书')
 w.history.forward()
 await expectPage('设置','账号与数据')
 await navPage('账号管理','员工账号')
 await press('新建员工')
 const username=await until(()=>query('main .staff-form [name=username]'),'新员工草稿')
 await inp(username,'local_example')
 const originalConfirm=w.confirm, warnings=[]
 w.confirm=msg=>{warnings.push(msg);return false}
 const staffEntry=w.history.state.compact
 w.history.go(-2)
 await until(()=>warnings.length&&w.history.state?.compact===staffEntry,'取消跨两页后退时停留在账号草稿')
 assert.equal(warnings.length,1)
 assert.equal(w.location.hash,'#staff')
 assert.equal(username.value,'local_example')
 assert.ok(username.isConnected)
 await expectPage('账号管理','员工账号')
 w.confirm=originalConfirm
 await press('返回列表')
 await until(()=>!username.isConnected,'取消模拟员工草稿')
 await press('工作台')
 await until(()=>query('#home-tools')?.hidden,'从设置返回工作台')
 assert.equal(query(page),null)
 assert.equal(query('dialog[open]'),null)
 console.log('通过 · 连续从侧栏切换账号、助手、飞书和设置，右侧单页呈现，左侧始终可用')
 await press('更多操作')
 assert.ok(!query('#home-tools').hidden)
 await press('收起操作')
 assert.ok(query('#home-tools').hidden)
 await press('更多操作')
 await homeTool('订单与价表')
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
 const showTools=()=>query('main [data-workspace-page] .desk-navigation details:not([open]) summary')?.click()
 showTools()
 await press('平台手续费')
 await until(()=>find('main [data-workspace-page] strong','平台手续费核对'),'平台手续费核对')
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
   const el=await until(()=>Array.from(document.querySelectorAll('main [data-workspace-page] button')).find(e=>!e.disabled&&e.textContent.includes(label)),label)
   el.click()
   await wait(80)
 }
 showTools()
 await inDesk('开票池')
 await inDesk('待开票')
 await inDesk('检查开票资料')
 await until(()=>find('main [data-workspace-page] [role="status"]','未提交开票'),'开票预检')
 console.log('通过 · 手续费查询、订单备注保存和隔离、开票预检')
 await close()
 await homeTool('千川日报核对')
 const priority='有余额且有消耗优先'
 const firstAccount=()=>query('main [data-workspace-page] .am-record .am-open')?.textContent||''
 await until(()=>firstAccount().includes('190000000000987652'),'单户余额和昨日消耗优先')
 assert.equal(find('main [data-workspace-page] button',priority).getAttribute('aria-pressed'),'true')
 await inDesk(priority)
 await until(()=>firstAccount().includes('190000000000987650'),'关闭优先恢复监控顺序')
 await inDesk(priority)
 await until(()=>firstAccount().includes('190000000000987652'),'重新开启余额优先')
 assert.equal(document.querySelectorAll('main [data-workspace-page] .am-record').length,3)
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
 await until(()=>query('main [data-workspace-page]').textContent.includes('已回查 3 户方舟资料'),'确认补录回查')
 console.log('通过 · 昨日千川三个账户分项已补录并回查')
 await close()
 await homeTool('发票与回款')
 const bp=await detail('银行流水逐笔核对')
 await inp(bp.querySelector('textarea'),bank)
 const beforeBank=w.confirm,bankWarnings=[]
 w.confirm=msg=>{bankWarnings.push(msg);return false}
 find('aside.rail button','设置').click()
 await wait(35)
 assert.equal(bankWarnings.length,1)
 assert.match(bankWarnings[0],/流水还未核对/)
 assert.ok(bp.isConnected&&bp.querySelector('textarea').value===bank)
 w.confirm=beforeBank
 await press('核对银行流水')
 await until(()=>bp.textContent.includes('核对一致 1 /'),'回款对平')
 await inp(bp.querySelector('textarea'),bank.replace('78.00','77.00'))
 await press('核对银行流水')
 await until(()=>bp.textContent.includes('核对一致 0 /'),'回款异常')
 console.log('通过 · 原始流水 78 元核对一致，77 元提示差异')
 await close()
 await homeTool('员工与飞书')
 const staff=await detail('飞书推送检查')
 console.log('通过 · '+staff.textContent.slice(0,90))
 await close()
 await homeTool('吉客云续采')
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
 await inp(query('input[aria-label="筛选客户与账户"]'),'98765')
 await until(()=>document.querySelectorAll('.ax-list .account-link').length===3,'共同尾号范围覆盖全部演练账户')
 await press('查看当前筛选的监控')
 await until(()=>find('main [data-workspace-page] button',priority)?.getAttribute('aria-pressed')==='false','监控页同步排序偏好')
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
 const rowAction=txt=>Array.from(saleRow()?.querySelectorAll('button')||[]).find(e=>e.textContent.includes(txt))
 assert.ok(!rowAction('申请开票'))
 assert.ok(!rowAction('登记进项'))
 await press('校准维护')
 await press('全部订单')
 const priceAction=label=>[...(find('.sw-price tr','SIM-0007')?.querySelectorAll('button')||[])].find(b=>b.textContent.includes(label))
 ;(await until(()=>priceAction('登记进项'),'核价独立入口')).click()
 const entry=await until(()=>query('dialog.sales-desk[open] form.incoming-form'),'独立进项')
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
 await until(()=>find('dialog.sales-desk[open] .incoming-record','IN-DEMO-0007'),'独立进项回读')
 await close()
 await until(()=>priceAction('异名已审核'),'原厂异名确认后回显')
 priceAction('异名已审核').click()
 await until(()=>find('dialog','模拟原厂另一品名'),'打开品名对照')
 await close()
 await press('分销')
 await until(()=>orderSelect()?.value==='none','下游免票不受进项影响')
 console.log('通过 · 零售无需开票独立登记进项，异名核对与销售单回读')
 assert.deepEqual(errors,[])
 w.close()
}
try{await main();server.stdin.end();await wait(150);process.exit(0)}
catch(e){
 console.error(String(e),e.stack?.slice(0,300),errors)
 console.error(globalThis.document?.querySelector('dialog[open], main [data-workspace-page]')?.textContent.slice(0,950)||globalThis.document?.body.textContent.slice(0,200))
 server.stdin.end()
 await wait(150)
 process.exit(1)
}
