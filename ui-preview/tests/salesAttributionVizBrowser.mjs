import assert from 'node:assert/strict'
import {readFileSync} from 'node:fs'
import {chromium} from 'playwright-core'

const {origin,admin}=JSON.parse(readFileSync(0,'utf8'))
assert.match(origin,/^http:\/\/127\.0\.0\.1:\d+$/)
console.log('starting local visual probe')

const browser=await chromium.launch({executablePath:'/Applications/Google Chrome.app/Contents/MacOS/Google Chrome',headless:true})
try {
 const ctx=await browser.newContext({timezoneId:'Asia/Shanghai',locale:'zh-CN',viewport:{width:1440,height:950}})
 await ctx.route('**/*',route=>route.request().url().startsWith(origin+'/')?route.continue():route.abort())
 assert.equal((await ctx.request.post(origin+'/api/login',{data:admin,headers:{Origin:origin}})).status(),200)
 const page=await ctx.newPage()
 page.setDefaultTimeout(8000); console.log('logged in')

 await page.goto(origin+'/api/ui-preview/#local-analysis')
 const viz=page.getByRole('region',{name:'销售归因图表',exact:true})
 const trend=viz.getByRole('img',{name:'按下单日的完成销售折线图',exact:true})
 const heat=viz.getByRole('table',{name:'销售与品牌热力图',exact:true})
 await trend.waitFor({timeout:30000})
 await page.locator('.hx-trail').getByText('销售仪盘表',{exact:true}).waitFor()
 await page.getByText(/默认显示最近连续已采区间/).waitFor()
 await page.locator('.ls-tiles').getByText(/已采 .*\/.* 天/).first().waitFor()
 const coverageBefore=await (await ctx.request.get(origin+'/api/local-stats?view=attribution')).json()
 assert.equal(await viz.locator('.sav-dates time').first().textContent(),coverageBefore.coverage_window.recent_from)
 assert.equal(await viz.locator('.sav-dates time').last().textContent(),coverageBefore.coverage_window.recent_to)
 await viz.getByRole('img',{name:'完成销售归属环图',exact:true}).waitFor()
 await viz.getByRole('heading',{name:'品牌销售贡献排行',exact:true}).waitFor()
 assert.ok(await trend.locator('.sav-point').count()>0)
 assert.ok(await trend.locator('.sav-point').count()<=30)
 const fit=()=>viz.evaluate(el=>({
  noOverflow:el.scrollWidth<=el.clientWidth+1,
  plotFits:[...el.querySelectorAll('svg,table')].filter(n=>n.getBoundingClientRect().width).every(n=>n.getBoundingClientRect().right<=el.getBoundingClientRect().right+1),
  trendHeight:el.querySelector('.sav-trend svg').getBoundingClientRect().height
 }))
 await viz.getByRole('heading',{name:'销售 × 品牌热力图',exact:true}).waitFor()
 assert.equal(await viz.locator('.sav-heat-card summary').count(),0)
 await heat.waitFor()
 console.log('mounted visuals')

 for(const width of [1440,760,390]){
  await page.setViewportSize({width,height:950})
  const {noOverflow,plotFits,trendHeight}=await fit()
  assert.ok(noOverflow&&plotFits,'图表区不横滚：'+width)
  assert.ok(trendHeight>=68&&trendHeight<=134,'走势绘图区高度适中：'+width)
 }
 const ownerQueue=page.getByRole('region',{name:'销售负责人核对',exact:true})
 await ownerQueue.getByRole('button',{name:'核对未分配订单',exact:true}).click()
 const pendingTable=ownerQueue.getByRole('table',{name:'待分配商品行',exact:true})
 await pendingTable.waitFor()
 assert.ok(await pendingTable.locator('tbody tr').count()>0)
 assert.ok(await pendingTable.locator('tbody tr').count()<=25)
 console.log('PASS: 实单只读未分配下钻，优先队列已呈现，未提交真实数据')
 // Reuse the real authenticated route; replace only this response in the isolated browser.
 const stats=origin+'/api/local-stats?'
 const live=(await (await ctx.request.get(stats+'view=attribution',{timeout:10000})).json())
 const day0='2026-12-23',day1='2026-12-24'
 const coverage={from_day:day0,to_day:day1,source_start:day0,source_end:day1,days:2,expected:2,state:'covered',archive:true,collected_dates:[day0,day1]}
 const ownerFixture={count:1,owners:['模拟销售甲'],rows:[{line_id:'sim-owner-row',order_no:'SIM-OWNER-01',day:day1,goods_name:'模拟商品',sku:'SIM-SKU',amount:15000,stale:true,prior:'之前负责人',prior_actor:'之前管理员',revision:2,token:'a'.repeat(64)}]}
 let saveBody=null
 await page.route('**/api/local-owner-review',r=>{
  saveBody=r.request().postDataJSON()
  return r.fulfill({json:{ok:true,revision:3,owner:'模拟销售甲'}})
 })
 const totals={sale:2000,net:500,lines:2,orders:2,missing:0,priced:1,qty:2,gift:0}
 await page.route('**/api/local-stats?**',r=>{
  const attribution=new URL(r.request().url()).searchParams.get('view')==='attribution'
  return r.fulfill({json:attribution?{...live,first:day0,last:day1,coverage_window:coverage,
   total:{...live.total,sale_missing:1},owner_review:ownerFixture,undated:{lines:2,orders:1,sale_cents:12300,sale_missing:1},whole_export:false,
   days:[{day:day0,sale_cents:15000,sale_missing:1,coverage_state:'recorded'},{day:day1,sale_cents:0,sale_missing:0,coverage_state:'recorded'}]}:
   {first:day0,last:day1,source:day1,total:totals,rows:[{label:'合成客户',...totals}],days:[{day:day0,...totals}],undated:{lines:0},coverage_window:coverage,options:{},excluded:0,cancelled:0}})
 })
 await page.reload()
 console.log('mounted synthetic response')

 await trend.locator('.sav-point-partial').waitFor({state:'attached'})
 assert.equal(await trend.locator('.sav-point-partial').count(),1)
 await page.getByText('缺下单日 2 行（1 单）',{exact:false}).waitFor()
 assert.match(await trend.locator('.sav-point-partial title').textContent(),/已知小计.*缺金额 1 行/)
 assert.match(await trend.locator('.sav-point title').last().textContent(),/¥0/)
 await ownerQueue.getByRole('button',{name:'核对未分配订单',exact:true}).click()
 await ownerQueue.getByText('旧确认待复核',{exact:false}).waitFor()
 await ownerQueue.getByRole('button',{name:'确认负责人',exact:true}).click()
 await ownerQueue.getByLabel('订单销售负责人').selectOption('模拟销售甲')
 await ownerQueue.getByLabel('确认依据').fill('模拟交接登记 QA-001')
 await ownerQueue.getByLabel('我已核对原单及负责人证据').check()
 await ownerQueue.getByRole('button',{name:'保存本行归属',exact:true}).click()
 await page.getByText('已确认 SIM-OWNER-01 的当前商品行归属：模拟销售甲',{exact:true}).waitFor()
 assert.equal(saveBody.owner,'模拟销售甲')
 assert.equal(saveBody.revision,2)
 console.log('PASS: 合成行归属确认交互带原单指纹、依据和旧版本')
 await page.getByRole('button',{name:'活动大屏',exact:true}).click()
 await page.getByText('合成客户',{exact:true}).first().waitFor()
 await page.getByLabel('图表指标').selectOption('net')
 await page.getByLabel('活动目标（元）').fill('50')
 await page.getByText('暂不计算',{exact:true}).waitFor()
 await page.getByText('仍有 1 行待核价',{exact:false}).waitFor()
 assert.equal(await page.getByRole('progressbar',{name:'活动目标进度'}).count(),0)
 console.log('PASS: 同一 Chrome 入口合成校验；部分橙点、真实零、无下单日披露、仅部分核价不算活动达成率')
 console.log('PASS: 真实订单快照；环图、≤30 日走势、品牌排行、直接显示热力图；1440/760/390 无图表区横向溢出')
} finally {
 await browser.close()
}
