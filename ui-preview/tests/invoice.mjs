import {workspacePage,openWorkspaceDesk} from './workspacePage.mjs'
import fs from 'node:fs'
import assert from 'node:assert/strict'
import {chromium} from 'playwright-core'
const o=JSON.parse(fs.readFileSync(0,'utf8'))
const role=(scope,r,name)=>scope.getByRole(r,{name,exact:true})
const button=(scope,name)=>role(scope,'button',name)
const radio=(scope,name)=>role(scope,'radio',name)
const shown=async (scope,name)=>scope.getByText(name,{exact:true}).first().waitFor()
const check=async (scope,name)=>assert(await radio(scope,name).isChecked(),name+'未正确勾选')
const fit=async (p,label)=>{
 await p.waitForTimeout(140)
 const over=await p.evaluate(()=>[document.documentElement,...document.querySelectorAll('[data-workspace-page],dialog[open],.drawer-body,.ic-check')].map(el=>el.scrollWidth-el.clientWidth))
 assert(over.every(d=>d<=2),label+' 溢出像素 '+over)
 console.log('PASS',p.viewportSize().width,label,'溢出像素',over.join('/'))
}
async function run(b,user,width){
 const finance=user==='employee4', preview=user==='preview'
 const context=await b.newContext({viewport:{width,height:width>=900?1060:844},locale:'zh-CN',timezoneId:'Asia/Shanghai'})
 const p=await context.newPage()
 const panel=workspacePage(p)
 const click=async name=>button(p,name).first().click()
 const errors=[]
 p.setDefaultTimeout(5000)
 p.on('pageerror',e=>{errors.push(e.message);console.error('pageerror',e.message)})
 p.on('response',r=>{if(r.status()>=400&&r.status()!==401){let msg=new URL(r.url()).pathname+' '+r.status();errors.push(msg);console.error('response',msg)}})
 await p.route('**/*',r=>r.request().url().startsWith(o.url+'/')?r.continue():r.abort())
 const row=i=>panel.locator('tbody tr').filter({hasText:o.rows[i].order_no})
 const openReport=async ()=>{
   await openWorkspaceDesk(p,preview?'查销售单与试算':finance?'销售对账与开票':'销售对账与售后')
   await shown(panel,'查销售单')
   if(!preview){
     await click(finance?'对账与开票':'销售对账')
     await row(0).waitFor()
   }
 }
 try{
   await p.goto(o.url+'/')
   await p.locator('#username').fill(user)
   await p.locator('#password').fill(o.pwd)
   await p.locator('#submit').click()
   await openReport()
   await fit(p,user+' 进入销售工作台')
   if(!finance){
     assert.equal(await panel.getByRole('radio').count(),0)
     for(const text of ['对账与开票','财务核票','导出开票复核表','导出对账单','普票','专票'])assert.equal(await panel.getByText(text,{exact:true}).count(),0)
     const visible=await panel.innerText()
     for(const hidden of ['IN-001','OUT-001','TEST1234567890'])assert(!visible.includes(hidden))
   }else await exercise({p,panel,row,openReport,click,width})
   assert.deepEqual(errors,[])
 }catch(e){
   console.error(user,width,errors,(await p.locator('body').innerText()).slice(-1300))
   throw e
 }finally{await context.close()}
}
;(async()=>{
 const mac='/Applications/Google Chrome.app/Contents/MacOS/Google Chrome'
 const executablePath=process.env.PLAYWRIGHT_CHROMIUM_EXECUTABLE_PATH||(!process.env.CI&&fs.existsSync(mac)?mac:undefined)
 const b=await chromium.launch({executablePath,headless:true,args:['--disable-background-networking']})
 try{
   for(const [u,w] of [['employee4',1440],['employee4',390],['employee5',1280],['employee6',390],['preview',1280]])await run(b,u,w)
 }finally{await b.close()}
})().catch(e=>{console.error(e);process.exitCode=1})

async function exercise({p,panel,row,openReport,click,width}){
 const mobile=width<640
 const i=mobile?1:0
 const kind=mobile?'普票':'专票'
 const other=mobile?'专票':'普票'
 const current=row(i)
 const goods=o.rows[i].goods_name
 const suffix=mobile?'002':'001'
 const form=panel.locator('.ic-check')
 const input=label=>form.getByLabel(label,{exact:true})
 const fill=async(label,value)=>input(label).fill(value)
 const assertBlocked=async(btn,msg)=>{
   assert(await btn.isDisabled(),msg+' 时未阻断')
 }
 const save=async(action,trigger)=>{
   const response=p.waitForResponse(r=>r.request().method()==='POST'&&r.url()===o.url+'/api/sales-desk'&&r.request().postDataJSON().action===action)
   await trigger()
   const r=await response
   assert(r.ok(),action+' 返回异常 '+r.status())
   assert((await r.json()).ok)
 }
 const pick=async(n,kind)=>{
   const r=row(n)
   await save('invoice_kind',()=>kind?radio(r,kind).click():button(r,'清除').click())
   await r.locator('input[type="radio"]:enabled'+(kind?':checked[value="'+kind+'"]':'')).first().waitFor()
   if(kind)await check(r,kind)
   else await shown(r,'未选票种')
   assert.equal(await r.locator('input[type=radio]:checked').count(),kind?1:0)
 }
 const csv=async label=>{
   const [dl]=await Promise.all([p.waitForEvent('download'),click(label)])
   const raw=fs.readFileSync(await dl.path(),'utf8')
   const cells=raw.replace(/^\uFEFF/,'').trim().split(/\r?\n/).map(s=>s.slice(1,-1).split('","'))
   const [head,...items]=cells
   const result={}
   for(const item of items){
     assert.equal(item.length,head.length)
     const obj=Object.fromEntries(head.map((k,i)=>[k,item[i]]))
     result[obj['订单号']]=obj
   }
   return result
 }
 if(!mobile){
   assert.equal(await row(0).locator('input[type=radio]:checked').count(),0)
   const duplicate=await p.context().newPage()
   const second=workspacePage(duplicate)
   const alt=second.locator('tbody tr').filter({hasText:o.rows[0].order_no})
   duplicate.setDefaultTimeout(5000)
   await duplicate.route('**/*',r=>r.request().url().startsWith(o.url+'/')?r.continue():r.abort())
   await duplicate.goto(o.url+'/')
   await openWorkspaceDesk(duplicate,'销售对账与开票')
   await button(second,'对账与开票').click()
   await alt.waitFor()
   await pick(0,'普票')
   const validate=duplicate.waitForResponse(r=>r.request().method()==='POST'&&r.url()===o.url+'/api/sales-desk')
   await radio(alt,'专票').click()
   assert.equal((await validate).status(),409)
   await alt.locator('input[type=radio]:checked[value="普票"]').waitFor()
   await pick(0,'专票')
   let downloaded=false
   duplicate.on('download',()=>downloaded=true)
   await button(second,'导出对账单').click()
   await alt.locator('input[type=radio]:checked[value="专票"]').waitFor()
   assert.equal(downloaded,false)
   await duplicate.close()
   console.log('PASS 旧窗口保存返回冲突，未覆盖最新票种。旧窗口导出被拦截并刷新')

   await pick(1,'普票')
   await pick(2,'普票')
   await pick(2,'')
   await p.reload()
   await openReport()
   await check(row(0),'专票')
   await check(row(1),'普票')
   assert.equal(await row(2).locator('input[type=radio]:checked').count(),0)
   await shown(row(0),'待申请')
   await shown(row(1),'待申请')
   const file=await csv('导出对账单')
   assert.equal(Object.keys(file).length,3)
   for(let j=0;j<3;j++)assert.equal(file[o.rows[j].order_no]['票种'],['专票','普票','未选'][j])
   console.log('PASS 切换与清除逐行保存，刷新及销售对账 CSV 回读')
 }else{
   await shown(row(0),'三方一致')
   assert.equal(await row(0).getByRole('radio').count(),0)
   await check(row(1),'普票')
 }
 await button(current,'财务核票').click()
 await shown(form,'待申请')
 await check(form,kind)
 assert(await radio(form,other).isDisabled())
 const request=button(form,'财务确认，加入待开票')
 await fit(p,'财务核对进票')
 await form.getByLabel('客户抬头').selectOption(mobile?'1':'2')
 await fill('上游发票号码','IN-'+suffix)
 await fill('上游发票品名','品名不匹配')
 await fill('上游开票数量','3')
 await fill('上游开票金额（元）','48')
 await assertBlocked(request,'进票品名不一致')
 await fill('上游发票品名',goods)
 if(!mobile){
   await assertBlocked(request,'专票无税号')
   await form.getByLabel('客户抬头').selectOption('1')
 }
 await fill('上游开票金额（元）','48.01')
 await assertBlocked(request,'进项金额相差一分')
 await fill('上游开票数量','2')
 await fill('上游开票金额（元）','48.00')
 await assertBlocked(request,'进票数量有差异，缺少确认与说明')
 if(mobile){
   await fill('数量差异原因','模拟上游合并包装，进项总额已核对')
   await assertBlocked(request,'数量差异仅填写说明')
   await form.getByRole('checkbox',{name:/已核对进票总额并确认数量差异/}).check()
 }else await fill('上游开票数量','3')
 await save('invoice',()=>request.click())
 await shown(form,'待核对销项票')
 await fit(p,'提交后核对实际销票')
 if(!mobile){
   await click('登记财务交接')
   await fill('本行交接流水号','HAND-01')
   await fill('凭据编号或复核依据','测试交接')
   await form.getByRole('checkbox',{name:/已将开票申请交给财务/}).check()
   await save('invoice_handoff',()=>click('确认登记财务交接'))
   await shown(form,'已交接待回票')
 }
 assert.equal(await input('下游发票号码').inputValue(),'')
 assert.equal(await input('下游发票品名').inputValue(),'')
 assert.equal(await form.locator('input[type=radio]:checked').count(),0)
 const issue=button(form,'登记下游实票')
 const confirm=form.getByRole('checkbox',{name:/已核对下游实票、抬头及税号/})
 await form.getByLabel('实际抬头').selectOption('1')
 await radio(form,other).click()
 await fill('下游发票号码','OUT-'+suffix)
 await fill('下游发票品名',goods)
 await fill('下游开票数量','3')
 await fill('下游开票金额（元）','78.00')
 await assertBlocked(confirm,'实票票种不一致')
 await radio(form,kind).click()
 await form.getByLabel('实际抬头').selectOption('2')
 await assertBlocked(confirm,'实票抬头不一致')
 await form.getByLabel('实际抬头').selectOption('1')
 await fill('下游发票品名','品名不符')
 await assertBlocked(confirm,'实票品名不一致')
 await fill('下游发票品名',goods)
 await fill('下游开票数量','4')
 await assertBlocked(confirm,'实票数量不一致')
 await fill('下游开票数量','3')
 await fill('下游发票号码','in-'+suffix)
 await assertBlocked(confirm,'进销票号相同')
 await fill('下游发票号码','OUT-'+suffix)
 await fill('下游开票金额（元）','77.99')
 await assertBlocked(confirm,'实票金额相差一分')
 await fill('下游开票金额（元）','78.00')
 await assertBlocked(issue,'未人工确认实票')
 await confirm.check()
 await save('invoice_issued',()=>issue.click())
 const status=mobile?'已核差异':'三方一致'
 await shown(form,status)
 await fit(p,'核对完成 '+status)
 await shown(form,'OUT-'+suffix)
 await shown(form,'IN-'+suffix)
 assert.equal(await issue.count(),0)
 await click('本单对账与票种')
 await shown(current,status)
 assert.equal(await panel.locator('tbody tr').count(),1)
 await p.reload()
 await openReport()
 await shown(current,status)
 assert.equal(await current.getByRole('radio').count(),0)
 const review=await csv('导出开票复核表')
 assert.equal(Object.keys(review).length,i+1)
 const target=review[o.rows[i].order_no]
 for(const [field,expected] of Object.entries({'三方核对状态':status,'票种':kind,'台账品名':goods,'供货总额':'48.00','上游品名':goods,
 '进项票号':'IN-'+suffix,'上游开票金额':'48.00','上游开票数量':mobile?'2':'3','实开金额':'78.00','销项票号':'OUT-'+suffix,
 '实开票种':kind,'实开数量':'3','实开品名':goods,'进票数量差异已确认':mobile?'是':''}))assert.equal(target[field],expected,field)
 console.log('PASS',kind,status,'阻断不符、实际销项登记、刷新及导出核验')

 if(mobile){
   // A real HTTP write and read-back in the local temporary accounting book.
   const field=label=>panel.getByLabel(label,{exact:true})
   await button(current,'确认应收').click()
   await field('应收明细号').fill('SIM-AR-2')
   await field('我方收款主体').fill('测试主体')
   await field('账期天数').fill('15')
   await field('实际未收金额（元）').fill('52')
   await field('核对依据').fill('测试应收凭据')
   await panel.getByRole('checkbox',{name:/已核对付款记录/}).check()
   await save('receivable',()=>click('确认加入应收池'))
   await shown(panel,'在应收池查看')
   await click('售后工单')
   await panel.getByRole('combobox',{name:/状态/}).selectOption('已确认')
   await field('拟退 / 已退金额（元）').fill('15')
   await field('售后说明').fill('测试仅退款')
   await save('after',()=>click('保存售后工单'))
   await shown(panel,'工单 1 · 仅退款 · 已确认')
   await click('应收确认')
   await panel.getByText(/开票明细有差异/).waitFor()
   await click('财务开票')
   await shown(form,'需复核')
   await click('登记红字更正')
   await fit(p,'录入红字更正')
   await fill('凭据编号或复核依据','红字凭据-002')
   await fill('原销项票号','OUT-002')
   await fill('红字票号','RED-002')
   await fill('本行冲减金额（元）','15.01')
   await fill('本行冲减件数','0')
   await assertBlocked(form.getByRole('checkbox',{name:/已收到红字实票/}),'红冲差额一分')
   await fill('本行冲减金额（元）','15')
   await form.getByRole('checkbox',{name:/已收到红字实票/}).check()
   await save('invoice_correct',()=>click('确认登记红字更正'))
   await shown(form,'已核红字差额')
   await click('应收确认')
   assert.equal(await field('实际未收金额（元）').inputValue(),'37.00')
   await field('核对依据').fill('测试应收复核')
   await panel.getByRole('checkbox',{name:/已核对付款记录/}).check()
   await save('receivable',()=>click('确认调整余额'))
   await panel.getByText(/未收余额.*37.00/).waitFor()
   await p.reload()
   await openReport()
   await shown(current,'已核红字差额')
   const checked=(await csv('导出开票复核表'))[o.rows[i].order_no]
   assert.equal(checked['实开金额'],'78.00')
   assert.equal(checked['冲减后销项净额'],'63.00')
   assert.match(checked['红字票及冲减金额（本行）'],/RED-002/)
   console.log('PASS 手机财务先核定应收、录入退款、更正实票、重新核定 37 元、刷新及导出')

   // Separate third line: collect, refund beyond the unpaid portion, then register the actual return.
   await button(row(2),'确认应收').click()
   await field('应收明细号').fill('SIM-AR-3')
   await field('我方收款主体').fill('测试主体')
   await field('账期天数').fill('10')
   await field('实际未收金额（元）').fill('52')
   await field('核对依据').fill('测试退回核对')
   await panel.getByRole('checkbox',{name:/已核对付款记录/}).check()
   await save('receivable',()=>click('确认加入应收池'))
   await click('在应收池查看')
   const bill=panel.locator('article.cd-bill').filter({hasText:'SIM-AR-3'})
   await bill.locator('.cd-summary').click()
   await button(bill,'凭证核销').click()
   await field('收款流水号').fill('SIM-PAY-3')
   await field('凭证存档编号或位置').fill('模拟收款证明')
   await field('实际付款主体').fill('下游客户（模拟）')
   await field('本次核销金额（元）').fill('52')
   await panel.getByRole('checkbox',{name:/已核实凭证/}).check()
   await click('确认提交')
   await shown(bill,'已收齐')
   await bill.locator('.cd-summary').click()
   await button(bill,'查看销售原单').click()
   await click('售后工单')
   await panel.getByRole('combobox',{name:/状态/}).selectOption('已确认')
   await field('拟退 / 已退金额（元）').fill('30')
   await field('售后说明').fill('模拟收齐后退款')
   await save('after',()=>click('保存售后工单'))
   await shown(panel,'工单 1 · 仅退款 · 已确认')
   await click('应收确认')
   await panel.getByRole('combobox',{name:/原收款流水/}).selectOption('SIM-PAY-3')
   await field('退回流水号').fill('SIM-RETURN-3')
   await field('实际退回金额（元）').fill('4.01')
   await field('退回凭证编号或存档位置').fill('测试凭证')
   const ack=panel.getByRole('checkbox',{name:/款项已按原路退回/})
   await ack.check()
   await click('登记凭证退回')
   await panel.getByText(/不能超过本笔可退上限/).waitFor()
   await field('实际退回金额（元）').fill('4')
   assert(!(await ack.isChecked()))
   await ack.check()
   await fit(p,'凭证退回')
   await save('receipt_return',()=>click('登记凭证退回'))
   assert.equal(await field('实际未收金额（元）').inputValue(),'0.00')
   await field('核对依据').fill('退回已核实')
   await panel.getByRole('checkbox',{name:/已核对付款记录/}).check()
   await save('receivable',()=>click('确认调整余额'))
   await panel.getByText(/未收余额.*0.00/).waitFor()
   await p.reload()
   await openReport()
   const settled=(await csv('导出对账单'))[o.rows[2].order_no]
   assert.deepEqual([settled.已收金额,settled.凭证退回,settled.净收金额,settled.未收金额,settled.超收金额],
                    ['52.00','4.00','48.00','0.00','0.00'])
   await p.reload()
   await click('财务')
   const pool=p.getByRole('table',{name:'应收池汇总'}).locator('tbody tr').filter({hasText:'销售对账'})
   await pool.waitFor()
   const cells=await pool.locator('td').allTextContents()
   assert.deepEqual(cells.slice(1,6).map(c=>c.replace(/[^0-9.]/g,'')),['52.00','4.00','48.00','37.00','0.00'])
   await fit(p,'应收池汇总')
   console.log('PASS 手机 52 元凭证核销、超收 4 元、拒绝多退一分、关联原流水退回、导出和财务池不抵减另一单 37 元')
 }
}
