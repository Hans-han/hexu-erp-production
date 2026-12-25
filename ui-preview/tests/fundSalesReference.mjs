import {chromium} from 'playwright-core'
import {test} from 'node:test'
import assert from 'node:assert/strict'
import {resolve} from 'node:path'
import {fileURLToPath} from 'node:url'
const entry='http://127.0.0.1/api/ui-preview/'
const start='2026-06-25 00:00:00',end='2026-12-24 23:59:59',observed='2026-12-25 09:00:00'
const web=process.env.OWNER_BOARD_BUILD||fileURLToPath(new URL('../web/',import.meta.url))
test('资金一盘表用独立的真实订单口径，不把空财务表误以为无销售',async()=>{
 const browser=await chromium.launch({headless:true,executablePath:process.env.PLAYWRIGHT_CHROMIUM_EXECUTABLE_PATH||'/Applications/Google Chrome.app/Contents/MacOS/Google Chrome'})
 try{
  const context=await browser.newContext()
  const page=await context.newPage()
  await context.route('**/*',r=>{
    const {href,pathname,searchParams}=new URL(r.request().url())
    if(href.startsWith(entry)){
      const asset=pathname.slice('/api/ui-preview/'.length)||'index.html'
      if(/^(index\.html|assets\/[A-Z0-9_-]+\.(css|js))$/i.test(asset))return r.fulfill({path:resolve(web,asset)})
    }
    switch(pathname){
     case '/api/session':return r.fulfill({json:{authenticated:true,role:'admin',username:'test',agent_feed:true,
       demo:false,ad_scoped:false,csrf:'fixture',today:'2026-12-25',local_context:'acceptance',order_calendar:true,
       modules:null,desk_access:['/api/sales-desk','/api/collection-desk'],desk_writes:[]}})
     case '/api/ui-preview/data/ads':return r.fulfill({json:{source:'qianchuan_agent',days:{'2026-12-24':[['11','户','101','客户',100,false]]}}})
     case '/api/local-book':return r.fulfill({json:{rows:[],version:0}})
     case '/api/local-stats':return r.fulfill({json:{ledger:true,rows:[],sources:{sales:{total:0,state:'ready',start,end}},
       spend:[{day:'2026-12-23',spend:1200,accounts:1,missing:0,review:0},{day:'2026-12-24',spend:null,accounts:2,missing:1,review:0}],order_coverage:{days:34,expected:183,start,end,observed_at:observed,archive:false}}})
     case '/api/collection-desk':return r.fulfill({json:{groups:[],rows:[],total:0,offset:0}})
     case '/api/trade/orders':
       assert.equal(searchParams.get('view'),'evidence')
       return r.fulfill({json:{source:'jackyun',state:'ready',start,end,observed_at:observed,
         summary:{orders:5,lines:6,sale_cents:1800,unknown_sales:0},completed:{orders:3,lines:3,sale_cents:1250,unknown_sales:0}}})
    }
    return r.fulfill({status:404,json:{}})
  })
  await page.goto(entry+'#local-fund-board')
  await page.getByRole('heading',{name:'资金报表',exact:true}).waitFor()
  const orders=page.getByRole('region',{name:'吉客云分销销售参考'})
  await orders.getByText('¥12.50',{exact:true}).waitFor()
  await orders.getByText(/已采 34 \/ 183 天/).waitFor()
  await page.getByText('应收与财务来源',{exact:true}).click()
  await page.getByText('当前财务单查询无记录',{exact:true}).waitFor()
  await page.getByText('实际收付待核实',{exact:true}).waitFor()
  assert.equal(await page.getByText('凭证笔数',{exact:true}).count(),0)
  await page.getByRole('heading',{name:'资金报表',exact:true}).waitFor()
  await page.getByRole('region',{name:'吉客云分销销售参考'}).getByText('¥12.50',{exact:true}).waitFor()
  const ad=page.getByRole('region',{name:'千川全域消耗',exact:true})
  await ad.getByText('已核实日期全域消耗小计',{exact:true}).waitFor()
  await ad.locator('.ls-tiles').getByText('¥12.00',{exact:true}).waitFor()
  await ad.getByText('缺金额日期',{exact:true}).waitFor()
  await page.getByRole('button',{name:'查看回款凭证',exact:true}).click()
  await page.getByRole('heading',{name:'应收与回款流水',exact:true}).waitFor()
  assert.equal(await page.getByText('本机草稿 · 未过账',{exact:true}).count(),0)
  await context.close()
 }finally{await browser.close()}
})
