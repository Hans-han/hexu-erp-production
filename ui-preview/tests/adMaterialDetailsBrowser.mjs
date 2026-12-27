import assert from 'node:assert/strict'
import {readFileSync} from 'node:fs'
import {chromium} from 'playwright-core'
const {origin,admin,adsDay}=JSON.parse(readFileSync(0,'utf8'))
assert.match(origin,/^http:\/\/127\.0\.0\.1:\d+$/)
const browser=await chromium.launch({executablePath:'/Applications/Google Chrome.app/Contents/MacOS/Google Chrome',headless:true})
try{
 const ctx=await browser.newContext({timezoneId:'Asia/Shanghai',locale:'zh-CN',viewport:{width:1440,height:950}})
 await ctx.route('**/*',route=>route.request().url().startsWith(origin+'/')?route.continue():route.abort())
 assert.equal((await ctx.request.post(origin+'/api/login',{data:admin,headers:{Origin:origin}})).status(),200)
 const page=await ctx.newPage()
 await page.goto(origin+'/api/ui-preview/#brand-spend')
 await page.getByRole('navigation',{name:'客户与广告视图'}).getByRole('button',{name:'客户清单',exact:true}).click()
 const cards=page.locator('.ab-metrics')
 const first=cards.getByRole('button',{name:/首发素材/}),quality=cards.getByRole('button',{name:/优质素材/})
 await first.waitFor({timeout:25000})
 const date=page.getByLabel('业务日期',{exact:true})
 const requested=process.env.ERP_MATERIAL_TEST_DAY??adsDay
 await date.fill(requested)
 const path='/api/local-video-material-evidence?day='+requested
 const response=await ctx.request.get(origin+path)
 assert.equal(response.status(),200)
 const evidence=await response.json()
 assert.doesNotMatch(await cards.textContent(),/方舟素材库小计|需千川返回|口径未对齐/)
 for(const [key,card] of [['first',first],['quality',quality]]){
  await card.click()
  const details=page.locator('.ab-chart')
  if(evidence.promotion_reference){
   await page.getByRole('region',{name:'同日参考占比'}).waitFor()
   await page.getByRole('table',{name:key==='first'?'方舟首发素材明细':'方舟千川优质素材明细'}).waitFor()
   assert.match(await page.locator('.am-filters').textContent(),new RegExp('匹配 '+evidence[key+'_rows']+' 条'))
   continue
  }
  await details.getByRole('heading',{name:'素材消耗占比',exact:true}).waitFor()
  if(evidence.state==='ready'){
   const amount=(evidence[key+'_cents']/100).toLocaleString('zh-CN',{minimumFractionDigits:2,maximumFractionDigits:2})
   await details.getByText(/方舟素材库小计/).waitFor()
   assert.ok((await details.textContent()).includes('¥'+amount))
  }else assert.doesNotMatch(await details.textContent(),/方舟素材库小计/)
 }
 console.log('PASS: Chrome 客户清单入口、短卡、点开独立素材明细；方舟证据状态='+evidence.state)
}finally{
 await browser.close()
}
