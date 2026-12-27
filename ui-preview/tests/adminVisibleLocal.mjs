import {chromium} from 'playwright-core'
import {readFileSync} from 'node:fs'
import assert from 'node:assert/strict'

const {origin,admin,focus}=JSON.parse(readFileSync(0,'utf8'))
assert.match(origin,/^http:\/\/127\.0\.0\.1:\d+$/)
const browser=await chromium.launch({executablePath:'/Applications/Google Chrome.app/Contents/MacOS/Google Chrome',headless:true})
const context=await browser.newContext({timezoneId:'Asia/Shanghai',locale:'zh-CN',viewport:{width:1440,height:950}})
const outside=[]
await context.route('**/*',r=>{
 if(r.request().url().startsWith(origin+'/'))return r.continue()
 outside.push(new URL(r.request().url()).pathname)
 return r.abort()
})
try {
 const auth=await context.request.post(origin+'/api/login',{data:admin,headers:{Origin:origin}})
 assert.equal(auth.status(),200)
 const page=await context.newPage()
 page.setDefaultTimeout(13000)
 const pageErrors=[], bad=[],seen=[]
 page.on('pageerror',e=>pageErrors.push(e.message.split('\n')[0]))
 page.on('response',r=>{
   const u=new URL(r.url())
   if(!u.pathname.startsWith('/api/')||u.pathname.includes('/assets/'))return
   const m=u.pathname+(u.searchParams.has('view')?'?view='+u.searchParams.get('view'):'')
   if(r.status()>=400)bad.push([r.status(),m]); else seen.push(m)
 })
 const nav=page.getByRole('complementary',{name:'主导航'})
 const btn=(scope,label)=>scope.getByRole('button',{name:label,exact:true})
 async function take(label) {
  // Async request rendering can follow the navigation and one source may be absent.
  await page.mainFrame().waitForFunction(()=>!Array.from(document.querySelectorAll('[role="status"]')).some(e=>e.getClientRects().length>0&&/正在打开页面|正在打开工作区/.test(e.textContent)),null,{timeout:4000}).catch(()=>{})
  await page.waitForTimeout(750)
  await page.mainFrame().waitForFunction(()=>!Array.from(document.querySelectorAll('[role="status"], .empty')).some(e=>e.getClientRects().length>0&&/正在读取|正在核对|读取中/.test(e.textContent)),null,{timeout:4500}).catch(()=>{})
  const main=page.locator('.frame main')
  const headings=(await main.locator('h1,h2').allTextContents()).map(x=>x.trim()).filter(Boolean).slice(0,10)
  const tables=await main.locator('table:visible').count()
  const rows=await main.locator('table:visible tbody tr').count()
  const warnings=await main.locator('[role="alert"]:visible,.empty:visible,.sub:visible,.live-warn:visible,.wb-note:visible,.feed-row:visible,.ea-status:visible,.la-sub:visible,.fx-caption:visible,.la-empty:visible,.la-note:visible,.lb-week-gap:visible,.lb-caption:visible').allTextContents()
  const notes=warnings.map(x=>x.trim()).filter(x=>/暂无|未能|未配置|未接入|未导入|未同步|暂不可|待核验|待读取|需要|禁止|无法|为空|已过期|读取失败|未核实|仅在|未登记|未绑定|不提供/.test(x)&&x.length<200)
  console.log(JSON.stringify({label,headings,tables,rows,warnings:[...new Set(notes)].slice(0,6),api:[...new Set(seen.splice(0))],bad:bad.splice(0),pageErrors:pageErrors.splice(0)}))
  assert.ok(headings.length||tables,label)
  if(['分销','分销：订单明细','分销：物流工作台','分销：销售业绩','分销：商品与库存','财务','往来：订单对账','校准：资料维护'].includes(label))assert.ok(rows>0,label+'缺少真实表行')
  if(label==='订单校对')assert.ok(await page.locator('.sc-grid .sc-item').count()>0,'订单校对需显示实际卡片')

 }
 async function navigate(label){
   const direct=btn(nav,label)
   if(await direct.count())return direct.click()
   await btn(nav,'更多功能').click()
   await btn(page.locator('#search-results'),label).click()
 }
 async function go(label){
   await navigate(label)
   await take(label)
 }
 async function tabs(label,prefix){
  const navigation=page.getByRole('navigation',{name:label,exact:true})
  const buttons=await navigation.getByRole('button').allTextContents()
  for(const v of buttons.map(s=>s.trim()).filter(Boolean)){
   await btn(navigation,v).click()
   await take(prefix+v)
  }
 }
 await page.goto(origin+'/api/ui-preview/')
 await page.getByRole('heading',{name:'经营总盘'}).waitFor()
 if(!focus){
 await take('工作台')
 await go('客户与广告')
 const adTabs=await page.getByRole('navigation').evaluateAll(ns=>ns.map(x=>x.getAttribute('aria-label')).filter(Boolean))
 for(const l of adTabs.filter(x=>/广告|投放|客户/.test(x)))await tabs(l,'广告：')
 const jump=page.getByRole('button',{name:'跳到最近有数据的一周',exact:true})
 if(await jump.isVisible()){await jump.click();await page.locator('.lb-group').first().waitFor();await take('广告：最近已核品牌周')}
 for(const label of ['日报','本周周报','今日余额预警']){
   const target=btn(page.locator('.frame main'),label)
   if(await target.isVisible()){await target.click();await take('广告：'+label);await page.goBack()}
 }

 await go('分销')
 await tabs('分销视图','分销：')
 await go('财务')
 await tabs('财务视图','财务：')
 await go('全部模块')
 const picker=page.locator('.hx-picker')
 if(await picker.isVisible()){
   const accountTab=btn(picker,'财务')
   await accountTab.click()
   const labels=await picker.locator('.hx-mgroup button').allTextContents()
   for(const label of labels.map(x=>x.trim()).filter(Boolean)){
     await btn(picker,label).click()
     await take('往来：'+label)
     await navigate('全部模块')
     await btn(picker,'财务').click()
   }
   await page.keyboard.press('Escape')
 }
 await go('订单校对')
 await go('校准维护')
 const cal=await page.getByRole('navigation').evaluateAll(ns=>ns.map(x=>x.getAttribute('aria-label')).filter(Boolean))
 for(const l of cal.filter(x=>/校准|校对|维护/.test(x)))await tabs(l,'校准：')
 }
 for(const label of ['资料空间','业务助手','飞书日报','账号管理','设置']){
  await go(label)
  if(label==='资料空间'){
    await btn(page.locator('.frame main'),'生成报表').click()
    await page.getByRole('combobox',{name:'报表类型'}).selectOption('parcel_outbound')
    const made=page.waitForResponse(r=>r.url()===origin+'/api/local-archive'&&r.request().method()==='POST')
    await btn(page.getByRole('dialog'),'生成并归档').click()
    const result=await made
    assert.equal(result.status(),200,'出库报表生成')
    assert.match((await result.json()).item.title,/出库与运单明细/)
    const button=page.getByRole('dialog').getByRole('button',{name:'下载 V1'})
    await button.waitFor()
    const download=page.waitForEvent('download')
    await button.click()
    assert.match((await download).suggestedFilename(),/\.xlsx$/)
    console.log(JSON.stringify({label:'资料空间：出库与运单明细已生成、归档和下载',draftOnly:true}))
    await page.getByRole('dialog').getByRole('button',{name:'关闭',exact:true}).click()
  }
  if(label==='业务助手'){
    const action=btn(page.locator('.frame main'),'分销汇总')
    await action.click()
    await page.locator('.ea-turn').first().waitFor()
    await take('业务助手：分销汇总返回')
  }
 }

 assert.deepEqual(outside,[],'验收页面不得访问外部网络')
} finally {
 await browser.close()
}
