import fs from 'node:fs'
import assert from 'node:assert/strict'
import {chromium} from 'playwright-core'

const o=JSON.parse(fs.readFileSync(0,'utf8'))
const mac='/Applications/Google Chrome.app/Contents/MacOS/Google Chrome'
const executablePath=process.env.PLAYWRIGHT_CHROMIUM_EXECUTABLE_PATH||(!process.env.CI&&fs.existsSync(mac)?mac:undefined)
const browser=await chromium.launch({executablePath,headless:true,args:['--disable-background-networking']})
const errors=[]
const button=(p,name)=>p.getByRole('button',{name,exact:true}).first()
const see=(p,text)=>p.getByText(text).first().waitFor()
const click=(p,name)=>button(p,name).click()
const dialog=p=>p.locator('dialog[open]')
async function photo(p,name){
 if(process.env.HX_TEST_SCREENSHOTS)await p.screenshot({path:process.env.HX_TEST_SCREENSHOTS+'/'+name+'.png'})
}
async function open(name,width){
 const p=await browser.newPage({viewport:{width,height:960},locale:'zh-CN',timezoneId:'Asia/Shanghai'})
 p.setDefaultTimeout(5500)
 p.on('pageerror',e=>errors.push(e.message))
 p.on('response',r=>{if(r.status()>=400&&r.status()!==401)errors.push(new URL(r.url()).pathname+' '+r.status())})
 await p.route('**/*',r=>r.request().url().startsWith(o.url+'/')?r.continue():r.abort())
 await p.goto(o.url+'/')
 await p.locator('#username').fill(name)
 await p.locator('#password').fill(o.pwd)
 await p.locator('#submit').click()
 await click(p,'财务')
 return p
}
const why=async d=>{
 await d.getByLabel('操作原因').fill('本地验收，核对测试凭证')
 await d.getByRole('checkbox').check()
}
try{
 const admin=await open('staff',1360)
 await click(admin,'按销售单号查结算单')
 await see(admin,'暂无销售结算采集记录')
 await click(admin,'财务审批与月结')
 const d=dialog(admin)
 await click(d,'开启双人审批')
 await why(d)
 await click(d,'确认开启双人审批')
 await see(d,'已开启双人审批。')
 await click(d,'关闭')
 await click(admin,'客户资金')
 const f=await open('employee4',390)
 await click(f,'客户资金')
 const preview=await open('preview',1280)
 await click(preview,'客户资金')
 assert.equal(await button(preview,'登记资金').count(),0)
 assert.equal(await button(preview,'财务审批与月结').count(),0)
 async function post(kind,amount,fields,id){
   await click(f,'登记资金')
   const form=f.locator('.hx-funds')
   await form.getByLabel('资金用途').selectOption(kind)
   await form.getByLabel('入账客户').selectOption({label:'验收客户'})
   for(const [label,v] of Object.entries(fields))await form.getByLabel(label,{exact:true}).fill(v)
   await form.getByLabel('凭证索引').fill('验收凭证-'+id)
   await form.getByLabel('业务日期',{exact:true}).or(form.getByLabel('授信生效日')).fill(o.day)
   await form.getByLabel(/（元）/).fill(amount)
   await form.getByRole('checkbox').check()
   assert(await f.evaluate(()=>document.documentElement.scrollWidth<=innerWidth))
   if(kind==='advance')await photo(f,'mobile-entry')
   await click(form,'提交资金复核')
   await see(f,'已提交复核 #'+id)
   if(kind==='advance'){
     await click(f,'财务审批与月结')
     await click(dialog(f),'核对明细')
     await see(dialog(f),'须由另一位')
     assert.equal(await button(dialog(f),'确认审批').count(),0)
     await click(dialog(f),'关闭')
   }
   await click(admin,'财务审批与月结')
   await click(d,'核对明细')
   await see(d,'验收凭证-'+id)
   await d.getByLabel('审批意见').selectOption('approve')
   await why(d)
   if(kind==='apply')await photo(admin,'finance-approval')
   await click(d,'确认审批')
   await see(d,'已通过，已回读确认')
   await click(d,'关闭')
 }
 await post('credit','100',{'授信依据':'额度测试'},1)
 await post('advance','100',{'垫款单号':'D008','跟进人':'同事','约定到期日':o.day},2)
 await post('repay','32',{'对应垫款单号':'D008','银行流水号':'R008'},3)
 await post('deposit','80',{'银行流水号':'R009'},4)
 await post('apply','68',{'抵扣的垫款单号':'D008','原预存流水号':'R009','分配单号':'P001'},5)
 assert.equal(await admin.getByRole('button',{name:'刷新资金'}).count(),0)
 await see(admin,'已结清')
 await click(admin,'客户预存')
 await see(admin,'¥12.00')
 await photo(admin,'funds-readback')
 await click(f,'客户授信')
 await see(f,'¥100.00')
 await click(admin,'更多财务工具')
 await click(admin,'客户月度对账单')
 await d.getByLabel('对账客户').selectOption({label:'验收客户'})
 await d.getByLabel('对账月份').fill(o.day.slice(0,7))
 await see(d,'¥12.00')
 await click(d,'按当前版本存档')
 await see(d,'已回读核对存档 V1')
 await photo(admin,'statement')
 for(const name of ['客户核对版','内部财务版']){
   const [download]=await Promise.all([admin.waitForEvent('download'),click(d,'下载'+name)])
   assert.ok(download.suggestedFilename().endsWith('.xlsx'))
   assert.equal(await download.failure(),null)
 }
 assert.deepEqual(errors,[])
 console.log('PASS 财务手机送审、本人不可自审、另一人电脑复核、共享账号只读、垫款结清与剩余预存 12 元')
}catch(e){
 for(const p of browser.contexts().flatMap(c=>c.pages()))console.error((await p.locator('body').innerText()).slice(-490))
 console.error(errors)
 throw e
}finally{await browser.close()}
