import {chromium} from 'playwright-core'
import {test} from 'node:test'
import assert from 'node:assert/strict'
import {resolve} from 'node:path'
import {existsSync} from 'node:fs'
import {fileURLToPath} from 'node:url'

const entry='http://127.0.0.1/api/ui-preview/'
const assets=process.env.OWNER_BOARD_BUILD||fileURLToPath(new URL('../web/',import.meta.url))
const chrome='/Applications/Google Chrome.app/Contents/MacOS/Google Chrome'
const today='2026-12-25'
const desk_access=['/api/sales-desk','/api/collection-desk']
const summary={orders:2,lines:2,sale_cents:1314,unknown_sales:0}
const requests={
 '/api/trade/orders':{source:'jackyun',state:'ready',summary,completed:{orders:1,lines:1,sale_cents:314,unknown_sales:0},
  start:'2026-12-21 00:00:00',end:'2026-12-24 23:59:59',observed_at:'2026-12-25 09:00:00',
  rows:[{status:'9090',orders:1},{status:'1010',orders:1}]},
 '/api/ui-preview/data/ads':{source:'qianchuan_agent',days:{
   '2026-12-22':[['11','户一','101','客户',0,false]],
   '2026-12-24':[['11','户一','101','客户',400,false]],
   '2026-12-25':[['11','户一','101','客户',0,false],['12','户二','101','客户',null,false]]}},
 '/api/collection-desk':{groups:[{origin:'ERP',received:100,balance:null,late_amount:null,count:3,known:1,pending:2}],source:{state:'unconfigured'},today},
 '/api/local-stats':{total:{lines:3,profit_lines:0,profit_cents:null}},
 '/api/sales-desk':{rows:[],observed:'2026-12-25T12:00:00',snapshot:{state:'ready',rows:[],total:0}},
}
test('admin home shows source-linked charts and incomplete amounts, not visible to Sales',async()=>{
 const browser=await chromium.launch({headless:true,executablePath:process.env.PLAYWRIGHT_CHROMIUM_EXECUTABLE_PATH||(existsSync(chrome)?chrome:undefined)})
 try{
  for(const role of ['admin','sales']){
   const context=await browser.newContext({viewport:{width:1280,height:900},serviceWorkers:'block'})
   const page=await context.newPage()
   page.setDefaultTimeout(5000)
   const errors=[]
   page.on('pageerror',e=>errors.push(e.message))
   await context.route('**/*',r=>{
    const {href,pathname}=new URL(r.request().url())
    if(href.startsWith(entry)){
      const asset=pathname.slice('/api/ui-preview/'.length)||'index.html'
      if(/^(index\.html|assets\/[A-Z0-9_-]+\.(css|js))$/i.test(asset))
       return r.fulfill({path:resolve(assets,asset)})
    }
    if(pathname==='/api/session')return r.fulfill({json:{authenticated:true,username:'验收账号',role,today,
      demo:false,ad_scoped:false,csrf:'owner-board-fixture',agent_feed:role==='admin',can_read_products:true,local_context:'acceptance',
      modules:role==='sales'?['sales','sales_follow']:null,desk_access,desk_writes:desk_access}})
    if(requests[pathname])return r.fulfill({json:requests[pathname]})
    return r.fulfill({status:404,json:{}})
   })
   await page.goto(entry)
   if(role==='admin'){
    await page.getByRole('heading',{name:'经营总盘',exact:true}).waitFor()
    const kpis=page.locator('.ob-kpis')
    await kpis.getByRole('button',{name:'可计算毛利',exact:true}).getByText('缺可比出库成本 · 3 行待核',{exact:true}).waitFor()
    assert.deepEqual(await kpis.locator('.ob-kpi-label').allTextContents(),['已完成销售','可计算毛利','已登记净回款','已确认逾期应收'])
    await kpis.getByRole('button',{name:'已确认逾期应收',exact:true}).getByText('2 笔待确认或复核',{exact:true}).waitFor()
    assert.equal(await page.locator('.ob-ad-area .ob-ad-summary').count(),1)
    for(const width of [1280,760,390]){
     await page.setViewportSize({width,height:900})
     assert.ok(await kpis.evaluate(el=>el.scrollWidth<=el.clientWidth+1))
    }
    await page.setViewportSize({width:1280,height:900})
    const table=page.getByRole('table',{name:'销售、资金与广告来源及覆盖'})
    await table.getByRole('row',{name:/已完成销售金额.*¥3\.14/}).waitFor()
    await table.getByRole('row',{name:/可催未收.*待核实.*已确认本金 1 \/ 3 笔.*待确认／复核 2 笔/}).waitFor()
    await table.getByRole('row',{name:/千川已报消耗.*¥0.00.*部分已报/}).waitFor()
    await page.getByRole('button',{name:'看逐日金额',exact:true}).click()
    await page.getByText('¥0.00 · 部分已报',{exact:true}).waitFor()
    await page.getByRole('heading',{name:'订单状态分布'}).waitFor()
    if(process.env.OWNER_BOARD_SCREENSHOT)await page.screenshot({path:process.env.OWNER_BOARD_SCREENSHOT,fullPage:true})
    const routes=[['24','¥4.00'],['22','¥0.00'],['23','未取得日报']]
    for(const [dd,reason] of routes){
      const date='2026-12-'+dd
      const button=page.getByRole('button',{name:date+' 投放明细，'+reason,exact:true})
      await button.waitFor()
      if(dd==='22')await button.press('Enter')
      else await button.click()
      const day=page.getByRole('textbox',{name:'业务日期'}).or(page.getByLabel('业务日期')).first()
      await day.waitFor()
      assert.equal(await day.inputValue(),date)
      if(dd==='23')await page.getByText('所选日期没有千川账户数据。',{exact:true}).waitFor()
      await page.goBack()
      await page.getByRole('heading',{name:'经营总盘',exact:true}).waitFor()
      await page.getByRole('row',{name:/千川已报消耗.*2026-12-25/}).waitFor()
    }

   }else{
    await page.getByRole('heading',{name:'我的销售工作台',exact:true}).waitFor()
    assert.equal(await page.getByRole('heading',{name:'经营总盘',exact:true}).count(),0)
   }
   assert.deepEqual(errors,[])
   await context.close()
  }
 }finally{await browser.close()}
})
