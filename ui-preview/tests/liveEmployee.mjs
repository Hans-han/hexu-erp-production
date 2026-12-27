// Exercise the exact production assets under the same CSP, without any account or network access.
import {workspacePage,tradeView} from './workspacePage.mjs'
import assert from 'node:assert/strict'
import {after, before, test} from 'node:test'
import {existsSync} from 'node:fs'
import {fileURLToPath} from 'node:url'
import {resolve} from 'node:path'
import {chromium} from 'playwright-core'

const root = 'http://127.0.0.1'
const entry = '/api/ui-preview/'
const policy = "default-src 'none'; script-src 'self'; style-src 'self' 'unsafe-inline'; img-src data:; connect-src 'self'; form-action 'none'; base-uri 'none'; frame-ancestors 'none'"
const chrome = '/Applications/Google Chrome.app/Contents/MacOS/Google Chrome'
const web = process.env.PLAYWRIGHT_ERP_WEB_DIR || fileURLToPath(new URL('../web/',import.meta.url))
const today = '2026-12-15'
const id = '9000000000000421'
const snapshot = {state:'ready', start:'2026-12-08 00:00:00', end:'2026-12-15 10:30:00', observed_at:'2026-12-15 10:31:00'}
const stock = Array.from({length:31}, (_,i)=>({
  quantityId:String(i+100), skuId:String(i+200), goodsNo:'TEST-'+i, skuBarcode:'00000'+i,
  ownerId:'1', ownerName:'测试货主', warehouseId:'2', warehouseName:'测试仓', goodsName:'库存商品'+i,
  unitName:'件', useQuantity:i, currentQuantity:i
}))
const lines = ['A','B','B'].map((order_no,i)=>({
  order_no, line_id:String(i+1), goods_name:'库存商品'+i, sku:'TEST-'+i,
  ordered_at:(i?'2026-12-15':'2026-12-14')+' 08:00:00', status:'9090', qty:1, amount_cents:0, sale_cents:i===2?0:731, allocated_cents:i===2?0:615, gift:i===2?1:0
}))

function fixture(path, params) {
  switch (path) {
    case '/api/session':
      return {authenticated:true,username:'test',role:'viewer',today,agent_feed:true,demo:false,ad_scoped:false,can_edit_groups:true}
    case '/api/ui-preview/data/ads':
      return {source:'qianchuan_agent',days:Object.fromEntries(Array.from({length:14},(_,i)=>[
        '2026-12-'+String(i+1).padStart(2,'0'),[[id,'验收账户','101','验收客户',i<7?10000:12000,false]]
      ]))}
    case '/api/integrations':
      return {live_sources:[{channel:'stock',ok:true,count:stock.length,positive_rows:30,zero_rows:1,negative_rows:0,test_positive_rows:30,as_of:snapshot.end}]}
    case '/api/trade/stock':
      if(params.get('include_jackyun')==='1') return {jackyun:{...snapshot,kind:'inventory',rows:stock}}
      break
    case '/api/trade/settlements':
      if(params.get('side')==='ar') return {rows:[]}
      break
    case '/api/trade/orders': {
      if(params.get('source')!=='jackyun')break
      const base = {...snapshot,source:'jackyun',limit:50,offset:0,next_offset:null}
      if(params.get('view')==='evidence'&&params.get('group')==='status'&&params.get('scope')==='all')
        return {...base,summary:{orders:2,lines:3},completed:{orders:2,lines:3,sale_cents:1462,unknown_sales:0}}
      if(params.get('view')==='finance'){
        const kind=params.get('kind')
        if(kind==='customer_balance')return {kind,state:'unconfigured'}
        if(kind==='sales')return {...base,kind,total:1,rows:[{
          unit:'测试往来单位',company:'验收公司',date:today,bill_no:'BILL-1',amount_cents:null
        }]}
        break
      }
      const until=params.get('until'), q=params.get('q')||''
      const rows=lines.filter(r=>r.ordered_at.slice(0,10)<=until && (r.sku.includes(q)||r.order_no.includes(q)))
      const day_order_count=new Set(rows.filter(r=>r.ordered_at.slice(0,10)===until).map(r=>r.order_no)).size
      return {...base,until,rows,order_count:new Set(rows.map(r=>r.order_no)).size,day_order_count,total:rows.length}
    }
  }
}

let browser
before(async()=>{
  const executablePath=process.env.PLAYWRIGHT_CHROMIUM_EXECUTABLE_PATH || (!process.env.CI && existsSync(chrome)?chrome:undefined)
  browser=await chromium.launch({executablePath,headless:true})
})
after(async()=>{await browser?.close()})

const click=(page,name)=>page.getByRole('button',{name,exact:typeof name==='string'}).click()
const visible=(page,text)=>page.getByText(text,{exact:true}).waitFor()
const qualityShare=page=>page.getByLabel('千川优质素材消耗占比（%）',{exact:true})
const firstShare=page=>page.getByLabel('首发素材消耗占比（%）',{exact:true})
async function materialShares(page,q,f){
  await qualityShare(page).fill(q)
  await firstShare(page).fill(f)
}
async function open(t,{mobile=false,expire=false,read=fixture,onRefresh,employee,fragment='',login=false}={}){
  const context=await browser.newContext({
    viewport:mobile?{width:390,height:844}:{width:1440,height:900},
    locale:'zh-CN',timezoneId:'Asia/Shanghai',serviceWorkers:'block',isMobile:mobile,hasTouch:mobile
  })
  const errors=[]
  let stockReads=0
  let authenticated=!login
  t.after(async()=>{await context.close();assert.deepEqual(errors,[])})
  await context.route('**/*',route=>{
    const req=route.request()
    const {origin,pathname,searchParams}=new URL(req.url())
    if(origin===root && login){
      if(req.method()==='POST' && pathname==='/api/login'){
        authenticated=true
        return route.fulfill({json:{authenticated}})
      }
      if(req.method()==='GET' && (!authenticated && pathname==='/' || /^\/static\/compact-login\.(js|css)$/.test(pathname))){
        const asset=pathname==='/'?'compact-login.html':pathname.slice('/static/'.length)
        return route.fulfill({path:fileURLToPath(new URL('../../static/'+asset,import.meta.url)),headers:{'Content-Security-Policy':policy}})
      }
    }
    if(origin===root && employee && req.headers()['x-csrf-token']==='isolated-test' &&
       ['/api/assistant','/api/employee/feishu','/api/employee/feishu/send','/api/report-delivery','/api/ads/profit-preview'].includes(pathname)){
      return route.fulfill({json:employee(pathname,req.postDataJSON(),searchParams)})
    }
    if(origin===root && onRefresh && req.method()==='POST' && pathname==='/api/stock-refresh'
        && req.headers()['x-csrf-token']==='isolated-test' && req.postData()==='{}'){
      return route.fulfill({json:onRefresh()})
    }
    if(origin===root && req.method()==='GET'){
      const asset=pathname===entry||pathname==='/'?'index.html':pathname.slice(entry.length)
      if((pathname.startsWith(entry)||pathname==='/')&&/^(index\.html|assets\/[\w-]+\.(css|js))$/.test(asset)){
        return route.fulfill({path:resolve(web,asset),headers:{'Content-Security-Policy':policy}})
      }
      if(expire&&pathname==='/api/trade/stock'&&++stockReads>1)return route.fulfill({status:401,json:{}})
      const json=read(pathname,searchParams)
      if(json)return route.fulfill({json})
    }
    errors.push(req.method()+' '+pathname)
    return route.abort()
  })
  const page=await context.newPage()
  await page.clock.install()
  page.setDefaultTimeout(5000)
  page.on('pageerror',e=>errors.push(e.message))
  page.on('console',msg=>{
    if(msg.type()==='error'&&!(expire&&msg.text().includes('401')))errors.push(msg.text())
  })
  await page.goto(root+(fragment?'/':entry)+fragment)
  if(login){
    await page.getByLabel('账号').fill('isolated')
    await page.getByLabel('密码').fill('isolated')
    await click(page,'登录禾序 ERP')
  }
  await page.getByRole('heading',{name:fragment==='#stock-alerts'?'吉客云库存总表':'经营工作台'}).waitFor()
  return page
}

test('管理员查看采集截止提醒，订单页明确区分续采和已发布窗口',async t=>{
  const notice={name:'销售单',state:'soon',label:'采集计划还有 9 天截止 · 2026-12-27 23:59:59'}
  const page=await open(t,{read:(path,params)=>{
    const data=fixture(path,params)
    if(path==='/api/session')return {...data,role:'admin',sync_notices:[notice]}
    if(path==='/api/integrations')return {live_sources:[{channel:'jackyun',name:'销售单',state:'已保存续采进度',
      deadline:notice,as_of:snapshot.end,resume_at:'2026-12-15 13:00:00'}]}
    if(path==='/api/trade/orders')return {...data,resume_at:'2026-12-15 13:00:00'}
    return data
  }})
  await click(page,'查看截止时间')
  await page.getByText(/采集计划还有 9 天截止/).waitFor()
  await click(workspacePage(page,'账号与数据'),'返回上一页')
  await click(page,/^销售订单/)
  await page.getByText(/新一轮续采进度保存于 2026-12-15 13:00/).waitFor()
  await page.getByText(/修改时间 .*2026-12-15 10:30/).first().waitFor()
})

test('本次个人阈值随刷新保留，新会话隔离，飞书恢复公司规则',async t=>{
  let scope='one'
  const page=await open(t,{read:(path,params)=>path==='/api/session'
    ?{...fixture(path,params),stock_threshold:18,preference_scope:scope}:fixture(path,params)})
  const input=page.getByLabel('低可用阈值')
  await tradeView(page,'商品与库存')
  assert.equal(await input.inputValue(),'18')
  await input.fill('3')
  await page.reload()
  await tradeView(page,'商品与库存')
  assert.equal(await input.inputValue(),'3')
  await click(page,'恢复公司阈值 18')
  assert.equal(await input.inputValue(),'18')
  await input.fill('4')
  scope='two'
  await page.reload()
  await tradeView(page,'商品与库存')
  assert.equal(await input.inputValue(),'18')
  await input.fill('2')
  await page.evaluate(()=>{location.hash='stock-alerts'})
  await page.locator('.so-alerts[aria-pressed=true]').waitFor()
  assert.equal(await input.inputValue(),'18')
})

for(const mobile of [false,true])test('正式包 · 飞书库存卡片'+(mobile?'手机登录':'已登录')+'直达预警，同页再次打开清除旧筛选',async t=>{
  let reads=0
  const page=await open(t,{mobile,login:mobile,fragment:'#stock-alerts',read:(path,params)=>{
    if(path==='/api/session')return {...fixture(path,params),agent_feed:false}
    if(path==='/api/trade/stock')reads++
    return fixture(path,params)
  }})
  const verify=async()=>{
    await page.locator('.so-alerts[aria-pressed=true]').waitFor()
    assert.equal(await page.getByLabel('搜索库存').inputValue(),'')
    assert.equal(await page.getByLabel('选择仓库').inputValue(),'')
    assert.equal(await page.getByLabel('低可用阈值').inputValue(),'10')
    assert.equal(await page.locator('.so-table tbody tr').count(),10)
    assert.equal(page.url(),root+'/')
  }
  await verify()
  await page.getByLabel('低可用阈值').fill('2')
  await page.getByLabel('搜索库存').fill('TEST-1')
  await page.getByLabel('选择仓库').selectOption({index:1})
  await click(page,'分仓明细')
  await page.evaluate(()=>{location.hash='stock-alerts'})
  await verify()
  assert.equal(reads,2)
  await page.goBack()
  await page.getByRole('heading',{name:'吉客云库存明细'}).waitFor()
  assert.equal(await page.getByLabel('搜索库存').inputValue(),'TEST-1')
})

test('正式包 · 飞书登录跳转不接受带参数的片段',async t=>{
  const page=await open(t,{login:true,fragment:'#stock-alerts?next=//invalid.example'})
  assert.equal(page.url(),root+'/')
})

test('正式包 · 工作台去重单数与明细一致，修改截止日后重新统计',async t=>{
  const page=await open(t)
  await visible(page,'2 单')
  await visible(page,'31 个规格')
  assert.match(await page.getByRole('button',{name:/^库存总表/}).innerText(),/快照 12-15 10:30.*30 条可用记录疑似测试仓/)
  await page.getByRole('button',{name:/^库存预警 10 个/}).waitFor()
  assert.match(await page.getByRole('button',{name:/^销售订单/}).innerText(),/下单截至 2026-12-15 · 当日下单 1 单/)
  await click(page,/^销售订单/)
  await visible(page,'共 2 单 · 3 行')
  assert.equal(await page.getByLabel('订单截至日期').inputValue(),today)
  await click(page,'前一天')
  await visible(page,'共 1 单 · 1 行')
  await click(page,'A')
  const amounts=page.getByRole('dialog').getByLabel('商品销售金额明细')
  for (const value of ['¥7.31','¥6.15','¥0.00']) await visible(amounts,value)
  await click(page,'按货号查库存')
  await visible(page,'库存商品0')
  await click(page,'清空筛选')
  assert.equal(await page.locator('.lt-inventory tbody tr').count(),30)
  await click(page,'下一页')
  await visible(page,'库存商品0')
  await page.getByLabel('搜索库存').fill('0000030')
  await visible(page,'库存商品30')
  assert.equal(await page.locator('.lt-inventory tbody tr').count(),1)
})

test('正式包 · 财务缺数不记零，不从销售明细推断应收',async t=>{
  const page=await open(t)
  await click(page,/^核对应收应付/)
  await page.getByText(/销售单不自动计作应收款/).waitFor()
  const table=page.getByRole('table',{name:'销售财务单'})
  await visible(table,'—')
  assert.equal(await table.getByText('¥0.00').count(),0)
  await click(page,'客户余额')
  await page.getByText(/尚未接入客户余额/).waitFor()
  assert.equal(await table.count(),0)
  const reference=page.getByRole('region',{name:'分销销售参考'})
  await visible(reference,'¥14.62')
  await visible(reference,'不计入应收或实收')
  await click(page,/^查看全部订单明细/)
  await visible(page,'共 2 单 · 3 行')
})

test('正式包 · 财务并列显示区间空单和接口异常，手机重读后可核实真实零余额',async t=>{
  const counts={sales:0,customer_balance:0}
  const plan={times:['08:35','14:35','20:35'],until:'2026-12-27 23:59:59',next_at:'2026-12-15 14:35:00',expired:false,overdue:false}
  const page=await open(t,{mobile:true,read(path,params){
    if(params.get('view')!=='finance')return fixture(path,params)
    const kind=params.get('kind')
    counts[kind]++
    const empty={...snapshot,kind,limit:50,offset:0,next_offset:null,total:0,rows:[],attempted_at:'2026-12-15 11:05:00',pull_plan:plan}
    if(kind==='sales')return empty
    if(counts[kind]===1)return {...empty,state:'error',sync_error:'upstream_null'}
    return {...empty,total:1,rows:[{unit:'测试单位',company:'验收公司',date:'2026-12',amount_cents:0,available_cents:null}]}
  }})
  await click(page,'财务')
  await visible(page,'本期无记录')
  await visible(page,'同步异常 0030099009')
  await visible(page,'下次计划 2026-12-15 14:35')
  await click(page,'客户余额')
  await page.getByRole('alert').filter({hasText:/最近尝试时间 2026-12-15 11:05:00.*0030099009/}).waitFor()
  assert.equal(await page.getByText('¥0.00').count(),0)
  await page.getByText('采集时间',{exact:true}).click()
  await page.getByText(/每天 08:35、14:35、20:35/).waitFor()
  assert.ok(await page.evaluate(()=>document.documentElement.scrollWidth<=window.innerWidth))
  assert.equal(await page.getByRole('button',{name:'重新读取',exact:true}).count(),0)
  await page.clock.fastForward(61000)
  const table=page.getByRole('table',{name:'客户余额'})
  await visible(table,'¥0.00')
  await visible(table,'—')
  assert.deepEqual(counts,{sales:2,customer_balance:2})
})

test('正式包 · 品牌应付单和供应商余额分开，资金未登记不推算，岗位无权时不查询销售明细',async t=>{
  const requested=[]
  const page=await open(t,{read(path,params){
    if(path==='/api/session')return {...fixture(path,params),agent_feed:false,role:'finance'}
    if(path==='/api/trade/settlements')return {rows:[]}
    if(path==='/api/ads/advances')return {rows:[],date:today}
    if(path==='/api/trade/orders'){
      requested.push(params.get('view'))
      const kind=params.get('kind')
      if(kind==='supplier_balance')return {kind,state:'error',sync_error:'pending'}
      if(kind==='payable')return {...snapshot,kind,state:'stale',rows:[],limit:50,offset:0,total:0,next_offset:null}
    }
    return fixture(path,params)
  }})
  await click(page,'财务')
  await visible(page,'尚未接入')
  assert.equal(await page.getByRole('region',{name:'分销销售参考'}).count(),0)
  await click(page,'品牌应付')
  await visible(page,'历史数据')
  await visible(page,'待续采')
  await click(page,'供应商余额')
  await page.getByRole('alert').filter({hasText:/下轮继续采集/}).waitFor()
  await click(page,'客户资金')
  await page.getByText(/广告消耗不能证明已垫款/).waitFor()
  assert.deepEqual(requested,['finance','finance','finance','finance'])
})

test('正式包 · 库存重新读取遇到 401 后清除客户信息并引导重新登录',async t=>{
  const page=await open(t,{expire:true})
  await visible(page,'31 个规格')
  await page.getByText('验收客户',{exact:true}).first().waitFor()
  await click(page,/^库存总表/)
  assert.equal(await page.getByRole('button',{name:'重新读取',exact:true}).count(),0)
  await page.clock.fastForward(61000)
  await page.getByText(/登录已过期/).waitFor()
  assert.equal(await page.getByText('验收客户',{exact:true}).count(),0)
  assert.equal(await page.getByRole('link',{name:'打开正式站登录'}).getAttribute('href'),'/')
})

for(const mobile of [false,true])test('正式包 · '+(mobile?'手机':'桌面')+'搜索千川尾号，试算与对客扣点',async t=>{
  const page=await open(t,{mobile})
  async function fits(){
    const excess=await page.evaluate(()=>document.documentElement.scrollWidth-document.documentElement.clientWidth)
    assert.ok(excess<=1,'横向溢出 '+excess+' px')
  }
  await fits()
  await click(page,'全局搜索')
  const query=page.getByRole('searchbox',{name:'全局搜索'})
  await query.fill('0421')
  await query.press('Enter')
  assert.equal(await page.getByRole('combobox',{name:'选择投放账户'}).inputValue(),id)
  await fits()
  await click(page.getByRole('main'),'返点试算')
  // 7 × 120 × 1% + (120 − 100) × 7 × 1.5% + 840 × 0.50% = 14.70.
  await visible(page.locator('.rb-total'),'缺同范围素材占比')
  await page.getByLabel(/对客扣点/).fill('0.5')
  await qualityShare(page).fill('10')
  await visible(page.locator('.rb-profit'),'平台返点尚未算全')
  await firstShare(page).fill('10')
  await visible(page.locator('.rb-total'),'¥14.70')
  await visible(page.locator('.rb-profit'),'¥10.50')
  await fits()
})

test('返点试算未达增速门槛、负增量、零基数均不生成合计或折扣情景',async t=>{
  const page=await open(t)
  await findBusiness(page,'0421')
  const main=page.locator('main')
  await click(main,'返点试算')
  await click(main,'手动试算')
  const prior=main.getByLabel('参照期总消耗（元）',{exact:true})
  const now=main.getByLabel('激励期总消耗（元）',{exact:true})
  await main.getByLabel(/对客扣点/).fill('0')
  await prior.fill('700')
  await now.fill('770')
  await materialShares(main,'10','10')
  await visible(main.locator('.rb-total'),'返点规则待确认')
  await main.getByText(/未达门槛的返点规则未确认/).waitFor()
  await visible(main.locator('.rb-profit'),'平台返点尚未算全')
  await now.fill('600')
  await visible(main,'负增量处理规则未确认')
  await visible(main.locator('.rb-total'),'返点规则待确认')
  await prior.fill('0')
  await visible(main,'参照期为零，增速返点无法计算')
  assert.equal(await main.getByText(/两种情景|七折/).count(),0)
  await visible(main.locator('.rb-total'),'返点规则待确认')
})

test('正式包 · 只看正品可用为正的库存，可回查零值与缺失的锁定量',async t=>{
  const page=await open(t,{mobile:true})
  await click(page,/^库存总表/)
  await click(page,'分仓明细')
  await click(page,/^可用大于 0 · 30 条/)
  assert.equal(await page.locator('.lt-inventory tbody tr').count(),30)
  await click(page,/^可用为 0 · 1 条/)
  await visible(page,'库存商品0')
  assert.equal(await page.locator('.lt-inventory tbody tr').count(),1)
  await click(page,'核库存')
  const detail=page.getByRole('dialog')
  assert.match(await detail.innerText(),/锁定数量\s*未提供/)
  assert.match(await detail.innerText(),/当前库存\s*0/)
  await click(page,'关闭')
  await click(page,'清空筛选')
  assert.equal(await page.evaluate(()=>document.documentElement.scrollWidth<=window.innerWidth),true)
})

test('正式包 · 账户转出和转入后首页、月度和日耗跳转沿用同一客户与范围',async t=>{
  const page=await open(t,{read(path,params){
    if(path==='/api/session')return {...fixture(path,params),today:'2026-12-02'}
    if(path==='/api/ui-preview/data/ads')return {source:'qianchuan_agent',days:{
      '2026-12-01':[['1','甲固定','100','甲公司',10000,false],['2','转户号','100','甲公司',90000,false],['3','乙固定','200','乙公司',5000,false]],
      '2026-12-02':[['1','甲固定','100','甲公司',12000,false],['2','转户号','200','乙公司',10000,false],['3','乙固定','200','乙公司',5000,false]]
    }}
    return fixture(path,params)
  }})
  const company=page.locator('.summary-table tbody tr').filter({hasText:'甲公司'})
  assert.match(await company.innerText(),/88\.0%[\s\S]*1,120\.00/)
  assert.equal(await company.getByLabel('下降').count(),1)
  await click(company,'日耗')
  await click(page,'月度核对')
  const total=page.locator('.ax-totals strong').first()
  const first=page.locator('.ax-records tbody tr').filter({hasText:'12/01'})
  assert.equal(await total.innerText(),'¥1,120.00')
  assert.equal(await first.locator('b').first().innerText(),'¥1,000.00')
  assert.match(await first.innerText(),/900\.00/)
  await click(first,'查日耗')
  assert.equal(await total.innerText(),'¥1,000.00')
  await page.goBack()
  await click(page,'仅比较当前账户')
  assert.equal(await total.innerText(),'¥220.00')
  await click(first,'查日耗')
  assert.equal(await total.innerText(),'¥100.00')
  await click(page,'按每日归属')
  assert.equal(await total.innerText(),'¥1,000.00')
  await page.getByLabel('选择客户').selectOption('200')
  assert.equal(await total.innerText(),'¥50.00')
  assert.doesNotMatch(await first.innerText(),/900\.00/)
})

test('正式包 · 换码仍查原库存，单位冲突停止匹配，未绑定需主动搜索',async t=>{
  const binding={ownerId:'811',warehouseId:'999',skuId:'121',quantityId:'201',unitName:'件'}
  const row={...binding,goodsName:'商品甲',warehouseName:'东仓',skuBarcode:'BETA',useQuantity:4,currentQuantity:4}
  const other={...row,skuId:'122',quantityId:'202',goodsName:'商品乙',skuBarcode:'ALPHA',useQuantity:80,currentQuantity:80}
  const item={sku:'ALPHA',name:'商品甲',warehouse:'东仓',jackyun_binding:binding}
  const page=await open(t,{read(path,params){
    if(path==='/api/trade/groups')return {rows:[{code:'G1',name:'验收团',client:'甲',brand:'品牌',status:'进行中',
      starts_at:'2026-12-01 00:00:00',ends_at:'2026-12-20 23:59:59',sales:0,orders:0,items:[item]}]}
    if(path==='/api/trade/stock')return {jackyun:{...snapshot,kind:'inventory',rows:[row,other],
      hot_check:{state:'failed',attempted_at:snapshot.observed_at,total_barcodes:2,checked_barcodes:0,verified_ids:[],reason:'定向查询失败'}}}
    return fixture(path,params)
  }})
  async function lookup(label){
    await tradeView(page,'开团管理')
    await click(page,'验收团')
    await click(page,label)
    await page.getByText(/锁定量复核失败/).first().waitFor()
  }
  await lookup('核对绑定库存')
  const rows=page.locator('.lt-inventory tbody tr')
  assert.equal(await rows.count(),1)
  assert.match(await rows.innerText(),/商品甲[\s\S]*东仓/)
  assert.equal((await rows.locator('td').nth(4).innerText()).trim(),'4')
  await page.getByText(/条码已变化/).waitFor()
  await click(page,'核库存')
  await page.locator('dialog').getByText(/本轮未核实锁定量/).waitFor()
  await click(page,'返回列表')
  row.unitName='箱'
  await lookup('核对绑定库存')
  await page.getByText(/库存单位已变化/).waitFor()
  assert.equal(await rows.count(),0)
  assert.equal(await page.getByText('按原 SKU 搜索').count(),0)
  item.jackyun_binding=null
  await lookup('按 SKU 查库存')
  assert.equal(await rows.count(),0)
  await click(page,'按原 SKU 搜索')
  await visible(page,'商品乙')
  assert.equal(await page.getByLabel('搜索库存').inputValue(),'ALPHA')
})

test('正式包 · 财务采集待续查只显示上一次完整快照及时间',async t=>{
  const page=await open(t,{read(path,params){
    const res=fixture(path,params)
    return params.get('view')==='finance' && params.get('kind')==='sales'
      ? {...res,sync_error:'pending',attempted_at:'2026-12-15 11:00:00'} : res
  }})
  await click(page,/^核对应收应付/)
  await page.getByRole('alert').filter({hasText:/下轮继续采集/}).waitFor()
  await page.getByText(/上次成功同步于 2026-12-15 10:31:00/).waitFor()
  assert.match(await page.getByRole('table',{name:'销售财务单'}).locator('tbody tr td').nth(1).innerText(),/^BILL-1\s*2026-12-15$/)
})

for (const mobile of [false,true]) test('正式包 · '+(mobile?'手机':'桌面')+'库存总表预警、分仓负量和阈值联动',async t=>{
  let reads=0
  const item=(i,qty,overrides)=>({...stock[i],warehouseName:'南仓',useQuantity:qty,currentQuantity:qty,lockedQuantity:0,...overrides})
  const rows=[
    item(0,0), item(1,2), item(2,0,{currentQuantity:8,lockedQuantity:8}),
    item(3,-2), item(3,15,{quantityId:'404',warehouseId:'5',warehouseName:'北仓'}),
    item(4,1,{unitName:'箱',warehouseName:'仓库测试',warehouseId:'6'}),
    item(5,null,{unitName:'箱',warehouseName:'仓库测试',warehouseId:'6'})
  ]
  const page=await open(t,{mobile,read(path,params){
    if(path==='/api/trade/stock'){reads++;return {jackyun:{...snapshot,kind:'inventory',rows}}}
    return fixture(path,params)
  }})
  await visible(page,'6 个规格')
  const metric=page.getByRole('button',{name:/^库存总表/})
  assert.match(await metric.innerText(),/待核 1 个/)
  await page.getByRole('button',{name:/^库存预警 4 个/}).waitFor()
  await visible(page,'总量预警 3 · 分仓异常 1')
  await metric.click()
  const table=page.getByRole('table',{name:'库存总表'})
  await table.waitFor()
  assert.equal(reads,1,'首页和直接下钻复用一次只读查询')
  assert.equal(await table.locator('tbody tr').count(),6)
  const mixed=table.locator('tbody tr').first()
  assert.match(await mixed.innerText(),/库存商品3/)
  assert.match(await mixed.locator('.so-status').innerText(),/高于阈值[\s\S]*分仓为负/)
  assert.match(await mixed.locator('.so-issue').innerText(),/南仓 · 可用 -2 件[\s\S]*现存为负/)
  const fits=async()=>assert.ok(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth && document.querySelector('.so-table').scrollWidth <= document.querySelector('.so-table').parentElement.clientWidth+1))
  await fits()
  assert.equal(await page.locator('.stotal-primary dd').first().innerText(),'15')
  assert.match(await page.locator('.stotal-primary dd').last().innerText(),/已知 1[\s\S]*缺 1 个规格/)
  await click(page,/^库存预警/)
  assert.match(await page.locator('.so-filtered').innerText(),/仅统计预警规格/)
  assert.equal(await table.locator('tbody tr').count(),4)
  assert.doesNotMatch(await table.innerText(),/库存商品0|库存商品5/)
  await click(page,/^合计为负/)
  await visible(page,'当前筛选下没有对应规格。')
  await click(page,'查看全部规格')
  assert.equal(await table.locator('tbody tr').count(),6)
  await click(page,/^分仓为负/)
  await visible(table,'库存商品3')
  assert.match(await table.innerText(),/13 件/)
  assert.equal(await page.locator('.so-scope > .stotal .stotal-primary dd').innerText(),'13')
  assert.match(await page.locator('.so-scope').innerText(),/当前筛选小计 · 2 仓 · 2 条分仓明细/)
  await page.locator('.so-other summary').click()
  assert.equal(await page.locator('.so-other .stotal-primary dd').first().innerText(),'15')
  await page.locator('.so-other summary').click()
  await click(table,'查看分仓')
  await fits()
  const negative=page.locator('.so-warehouse').filter({hasText:'南仓'})
  assert.match(await negative.innerText(),/-2/)
  await click(negative,'核库存')
  await page.getByRole('dialog').getByText(/本轮未核实锁定量/).waitFor()
  await click(page,'返回列表')
  await click(page,'收起分仓')
  await click(page,/^库存预警/)
  await page.getByLabel('低可用阈值').fill('-1')
  await page.getByText(/请填 0 至/).waitFor()
  assert.equal(await table.locator('tbody tr').count(),4)
  await page.getByLabel('低可用阈值').fill('1')
  assert.equal(await table.locator('tbody tr').count(),3)
  await page.getByLabel(/排除仓名/).check()
  assert.equal(await table.locator('tbody tr').count(),2)
  await page.getByLabel('选择仓库').selectOption('2')
  assert.match(await table.innerText(),/-2 件/)
  await click(page,/^合计为负/)
  assert.equal(await table.locator('tbody tr').count(),1)
  assert.equal(await page.locator('.so-scope > .stotal .stotal-primary dd').innerText(),'-2')
  await click(page,'清空筛选')
  assert.equal(await table.locator('tbody tr').count(),6)
  await click(page,/^合计可用为正/)
  assert.equal(await table.locator('tbody tr').count(),3)
  await page.getByLabel('搜索库存').fill('000003')
  assert.equal(await table.locator('tbody tr').count(),1)
  await fits()
  assert.equal(reads,1)
})

test('正式包 · 变动窗口不能当全量库存或输出缺货预警',async t=>{
  const page=await open(t,{read(path,params){
    if(path==='/api/trade/stock')return {jackyun:{...snapshot,rows:stock}}
    return fixture(path,params)
  }})
  await visible(page,'未取得完整库存，查看详情')
  await click(page,/^库存总表/)
  await page.getByText(/仅列出变动记录/).waitFor()
  assert.equal(await page.getByRole('table',{name:'库存总表'}).count(),0)
  assert.equal(await page.getByRole('button',{name:/库存预警/}).count(),0)
})

test('正式包 · 应收先锁定同名客户再查单号，切回余额不带单号，拒绝旧接口跨客户结果',async t=>{
  const calls=[]
  const unit='验收客户'
  const page=await open(t,{mobile:true,read(path,params){
    if(params.get('view')!=='finance')return fixture(path,params)
    const kind=params.get('kind'),scope=params.get('exact_unit'),q=params.get('q')
    calls.push([kind,scope,q])
    const base={...snapshot,kind,limit:50,offset:0,next_offset:null,source_total:51,exact_unit:scope}
    const row={unit,company:'验收公司',date:today,bill_no:'XS051',amount_cents:1234}
    if(kind==='customer_balance')return {...base,total:1,rows:[{...row,date:'2026-12',amount_cents:0,bill_no:null}]}
    if(q==='OLD')return {...base,exact_unit:undefined,total:1,rows:[{...row,unit:'其他单位'}]}
    const rows=q&&!row.bill_no.includes(q)?[]:[row]
    return {...base,total:rows.length,rows}
  }})
  await click(page,'全局搜索')
  const query=page.getByRole('searchbox',{name:'全局搜索'})
  await query.fill('0421')
  await query.press('Enter')
  await page.getByRole('combobox',{name:'选择投放账户'}).waitFor()
  await click(page,'财务')
  const bills=page.getByRole('table',{name:'销售财务单'})
  await visible(bills,'¥12.34')
  assert.equal(await page.getByRole('button',{name:'下一页'}).count(),0)
  const search=page.getByRole('searchbox',{name:'搜索财务单号'})
  await search.fill('XS001')
  await search.press('Enter')
  await page.getByText(/当前筛选没有匹配记录/).waitFor()
  await click(page,'客户余额')
  await visible(page.getByRole('table',{name:'客户余额'}),'¥0.00')
  assert.equal(await search.count(),0)
  await click(page,'销售财务单')
  await search.fill('051')
  await search.press('Enter')
  await visible(bills,'¥12.34')
  await search.fill('OLD')
  await search.press('Enter')
  await page.getByText(/未能读取有效记录/).waitFor()
  assert.equal(await page.getByText('其他单位').count(),0)
  assert.ok(calls.every(([kind,scope,q])=>scope===unit&&(kind==='sales'||!q)))
  assert.ok(calls.some(([kind,scope,q])=>kind==='sales'&&q==='051'))
  assert.ok(await page.evaluate(()=>document.documentElement.scrollWidth<=window.innerWidth))
})

test('正式包 · 从资金页带入历史日，应收销售参考可单独恢复今日',async t=>{
  const until=[]
  const page=await open(t,{mobile:true,read(path,params){
    if(path==='/api/ads/advances')return {rows:[],date:params.get('date')}
    if(params.get('view')==='evidence')until.push(params.get('until'))
    return fixture(path,params)
  }})
  await click(page,'财务')
  await click(page,'客户资金')
  await click(page,'前一天')
  await click(page,'客户应收')
  const ref=page.getByRole('region',{name:'分销销售参考'})
  await visible(ref,'销售截至 2026-12-14')
  await visible(ref,'¥14.62')
  assert.equal(until.at(-1),'2026-12-14')
  await click(ref,'销售恢复今日')
  await visible(ref,'销售截至 '+today)
  await visible(ref,'¥14.62')
  assert.equal(until.at(-1),today)
  assert.ok(await page.evaluate(()=>document.documentElement.scrollWidth<=window.innerWidth))
})

for(const mobile of [false,true])test('正式包 · '+(mobile?'手机':'桌面')+'预警直达、翻页定位、重新读取、跨查订单和分仓恢复',async t=>{
  let reads=0
  const rows=Array.from({length:50},(_,i)=>({...stock[0],skuId:'s'+i,quantityId:'q'+i,goodsName:'规格'+i,goodsNo:'GO-'+i,useQuantity:-1}))
  rows.push({...rows[30],warehouseId:'9',warehouseName:'九号仓',quantityId:'qextra',useQuantity:5})
  rows.push({...stock[1],useQuantity:100})
  const page=await open(t,{mobile,read(path,params){
    if(path==='/api/trade/stock'){
      reads++
      return {jackyun:{...snapshot,kind:'inventory',rows}}
    }
    return fixture(path,params)
  }})
  await click(page,/^库存预警 50 个/)
  const table=page.getByRole('table',{name:'库存总表'})
  await table.waitFor()
  const q=page.getByLabel('搜索库存')
  const summary=page.locator('.so-scope > .stotal .stotal-primary dd')
  assert.equal(await summary.innerText(),'-45')
  assert.equal(await page.locator('.so-alerts').getAttribute('aria-pressed'),'true')
  await q.fill('GO-')
  await page.getByLabel('低可用阈值').fill('15')
  await click(page,'下一页')
  const first=table.locator('tbody tr').first()
  assert.match(await first.innerText(),/规格30/)
  const {y}=await first.boundingBox()
  assert.ok(y>50 && y<300,'翻页后首行位置 '+y)
  assert.equal(await page.locator('.so-list-start:focus').count(),1)
  await click(table,'查看分仓')
  rows[50].useQuantity=8
  await click(page,'分仓明细')
  await click(page,/^可用大于 0/)
  assert.equal(await page.locator('.lt-inventory tbody tr').count(),1)
  await click(page,'按规格汇总')
  assert.equal(await page.locator('.so-alerts').getAttribute('aria-pressed'),'true')
  assert.equal(await summary.innerText(),'-45')
  assert.equal(await table.locator('.so-expanded').count(),1)
  assert.equal(await page.getByRole('button',{name:'重新读取',exact:true}).count(),0)
  await page.clock.fastForward(61000)
  await page.getByText('第 2 / 2 页').waitFor()
  await summary.filter({hasText:'-42'}).waitFor()
  assert.equal(await summary.innerText(),'-42')
  assert.equal(reads,2)
  assert.equal(await q.inputValue(),'GO-')
  await click(page.locator('.so-warehouse').filter({hasText:'九号仓'}),'核库存')
  await click(page,'按货号查销售明细')
  await page.getByLabel('搜索吉客云销售单').waitFor()
  assert.equal(await page.getByLabel('搜索吉客云销售单').inputValue(),'GO-30')
  rows[50].useQuantity=9
  await page.goBack()
  const drawer=page.getByRole('dialog',{name:'核对库存'})
  await drawer.waitFor()
  assert.match(await drawer.innerText(),/正品可用\s+9/)
  await click(drawer,'返回列表')
  assert.equal(await q.inputValue(),'GO-')
  assert.equal(await page.getByLabel('低可用阈值').inputValue(),'15')
  assert.equal(await page.locator('.so-alerts').getAttribute('aria-pressed'),'true')
  assert.equal(await table.locator('.so-expanded').count(),1)
  assert.match(await first.innerText(),/规格30/)
  assert.ok(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth))
  assert.doesNotMatch(await page.evaluate(()=>JSON.stringify(history.state)+location.href),/GO-|GO%2D/)
})

test('正式包 · 按订单查库存后退回原行，重新匹配最新数据，不回放原金额或替代行',async t=>{
  let amount=731,removed=false
  const page=await open(t,{read(path,params){
    const base=fixture(path,params)
    if(path==='/api/trade/orders' && params.get('q')==='A'){
      if(removed)return {...base,order_count:0,total:0,rows:[]}
      return {...base,rows:base.rows.map(r=>({...r,sale_cents:amount}))}
    }
    return base
  }})
  await click(page,/^销售订单/)
  const q=page.getByLabel('搜索吉客云销售单')
  await q.fill('A')
  await visible(page,'共 1 单 · 1 行')
  await click(page,'A')
  await click(page,'按货号查库存')
  await visible(page,'库存商品0')
  amount=866
  await page.goBack()
  const drawer=page.getByRole('dialog',{name:'销售明细'})
  await visible(drawer,'¥8.66')
  assert.equal(await q.inputValue(),'A')
  await click(page,'按货号查库存')
  await visible(page,'库存商品0')
  removed=true
  await page.goBack()
  await page.getByText(/无法唯一确认原订单行/).waitFor()
  assert.equal(await drawer.count(),0)
  assert.equal(await q.inputValue(),'A')
})

async function findBusiness(page,term) {
  await click(page,'全局搜索')
  const input=page.getByRole('searchbox',{name:'全局搜索'})
  await input.fill(term)
  await input.press('Enter')
}

test('管理员只带入完整匹配的返点合同，恢复合同、导出月度核对并按原日期追查回款',async t=>{
  let valid=true
  const page=await open(t,{read:(path,params)=>{
    if(path==='/api/session')return {...fixture(path,params),role:'admin',can_manage_contracts:true,
      csrf:'isolated-test',desk_access:['/api/ad-monitor','/api/collection-desk'],desk_writes:[]}
    if(path==='/api/ad-monitor')return {day:params.get('day'),rows:[]}
    if(path==='/api/rebate-contracts'){
      assert.equal(params.get('company_id'),'101')
      assert.equal(params.get('accounts'),id)
      assert.equal(params.get('client'),'验收客户')
      assert.equal(params.get('start'),'2026-12-08')
      assert.equal(params.get('end'),'2026-12-14')
      return valid?{matched:true,source:'对客合同 #18',customer_bps:50}:
        {matched:false,customer_bps:null,issue:'合同仅覆盖部分日期，请按合同有效期拆分核算'}
    }
    if(path==='/api/collection-desk'){
      if(params.get('view')==='reminders')return {due:0}
      if(params.get('view')==='balances')return {today,access:{finance:true},groups:[],source:{state:'ready'}}
      assert.equal(params.get('view'),'split')
      const date='2026-12-14'
      assert.equal(params.get('account'),id)
      assert.equal(params.get('date'),date)
      assert.equal(params.get('history_day'),date)
      return {date,days:[date],accounts:[],access:{split:true},history_day:date,history:[],
        total:51,offset:Number(params.get('offset'))}
    }
    return fixture(path,params)
  }})
  await findBusiness(page,'0421')
  const main=page.locator('main')
  await click(main,'返点试算')
  await visible(main,'对客合同 #18 · 0.50%')
  await visible(main.locator('.rb-profit'),'平台返点尚未算全')
  await materialShares(main,'0','0')
  await visible(main.locator('.rb-profit'),'¥6.30')
  const pct=main.getByLabel(/对客扣点/)
  await pct.fill('1')
  await visible(main.locator('.rb-profit'),'¥2.10')
  await click(main,'恢复合同费率')
  await visible(main.locator('.rb-profit'),'¥6.30')
  valid=false
  await page.evaluate(()=>window.dispatchEvent(new Event('hexu:contract-change')))
  await visible(main,'合同仅覆盖部分日期，请按合同有效期拆分核算')
  assert.equal(await pct.inputValue(),'')
  await click(main,'月度核对')
  const file=page.waitForEvent('download')
  await click(main,'导出月度核对表')
  assert.ok((await file).suggestedFilename().includes(id))
  await click(main,'核对回款分配')
  await visible(page,'第 1 页 · 共 2 页')
  await click(page,'下一页')
  await visible(page,'第 2 页 · 共 2 页')
})

test('同一账户自选试算在日报、财务、工作台和浏览器往返保持一致，主动重置才回七天',async t=>{
  const page=await open(t)
  await findBusiness(page,'0421')
  const main=page.locator('main')
  await click(main,'返点试算')
  const pct=page.getByLabel(/对客扣点/)
  await pct.fill('1')
  await materialShares(page,'10','10')
  await visible(main.locator('.rb-total'),'¥14.70')
  await click(page,'调整周期')
  await page.getByLabel('激励期开始').fill('2026-12-12')
  await click(page,'应用周期')
  async function trial(){
    await visible(main.locator('.rb-total'),'缺同范围素材占比')
    await visible(main,'激励期 · 3 天')
    assert.equal(await pct.inputValue(),'1')
    assert.equal(await qualityShare(main).inputValue(),'')
    assert.equal(await firstShare(main).inputValue(),'')
  }
  await trial()
  for(const [tab,root,action] of [['日耗明细',main,'返点试算'],['日耗明细',main.locator('.ax-totals'),'试算返点'],
      ['月度核对',main.locator('.ax-totals'),'试算返点']]){
    await click(main,tab)
    await main.locator('.ax-totals').getByText(/12\/12 – 12\/14 返点/).waitFor()
    await click(root,action)
    await trial()
  }
  await click(page,'财务')
  await click(page,'返回当前客户')
  await trial()
  await page.goBack()
  await page.goBack()
  await trial()
  await click(page,'工作台')
  await click(page,/自选周期返点/)
  await trial()
  await click(page,'恢复近 7 天')
  await visible(main.locator('.rb-total'),'缺同范围素材占比')
  await visible(main,'激励期 · 7 天')
  assert.equal(await qualityShare(main).inputValue(),'')
  assert.equal(await pct.inputValue(),'1')
})

test('缺失当天归属时不请求全客户财务，不让完整账户 ID 静默跨到销售单',async t=>{
  const requests=[]
  const once='9000000000000611'
  const page=await open(t,{read(path,q){
    if(q.get('view')==='finance'||path==='/api/trade/settlements')requests.push(q.toString())
    const data=fixture(path,q)
    if(path==='/api/ui-preview/data/ads')data.days['2026-12-14'].push([once,'新店','102','客户乙',500,false])
    return data
  }})
  await findBusiness(page,once)
  await click(page,'前一天')
  await visible(page,'查看 2026-12-14')
  await click(page,'财务')
  await visible(page,'查看全部获准客户')
  assert.deepEqual(requests,[])
  await findBusiness(page,once)
  await page.getByRole('dialog').waitFor()
  await click(page.getByRole('dialog'),/客户乙 · 2026-12-14/)
  assert.equal(await page.getByLabel('选择投放账户').inputValue(),once)
  await click(page,'前一天')
  await click(page,'财务')
  await click(page,'查看 2026-12-14')
  await page.getByLabel('清除客户范围').waitFor()
  await page.getByText('销售财务单',{exact:true}).first().waitFor()
  const sales=requests.filter(q=>q.includes('view=finance'))
  assert.ok(sales.length>0)
  assert.ok(sales.every(q=>new URLSearchParams(q).get('exact_unit')==='客户乙'))
  await click(page,'返回当前客户')
  await click(page,'前一天')
  await click(page,'财务')
  await click(page,'查看全部获准客户')
  await page.getByLabel('搜索财务记录').waitFor()
})

test('货号回车进入库存，模糊词须选择业务，输入法确认不会跳转',async t=>{
  const page=await open(t,{mobile:true})
  await page.getByRole('button',{name:/^库存总表/}).waitFor()
  await findBusiness(page,'TEST-1')
  assert.equal(await page.getByLabel('搜索库存').inputValue(),'TEST-1')
  assert.equal(await page.locator('td.so-available').count(),1)
  await click(page,/改为模糊搜索/)
  assert.equal(await page.locator('td.so-available').count(),11)
  await findBusiness(page,'不确定的名称')
  const box=page.getByRole('searchbox',{name:'全局搜索'})
  await box.dispatchEvent('keydown',{key:'Enter',isComposing:true})
  await page.getByRole('dialog').waitFor()
  await box.press('ArrowDown')
  await box.press('Enter')
  await page.getByLabel('搜索吉客云销售单').waitFor()
  assert.equal(await page.getByLabel('搜索吉客云销售单').inputValue(),'不确定的名称')
})

test('库存刷新只由授权员工点击触发，跨页后使用最新库存并保留搜索',async t=>{
  let posts=0, done=false
  const page=await open(t,{
    read(path,params){
      if(path==='/api/session')return {...fixture(path,params),can_refresh_stock:true,csrf:'isolated-test'}
      if(path==='/api/stock-refresh'){
        if(posts)done=true
        return {state:done?'complete':'idle'}
      }
      if(path==='/api/trade/stock')return {jackyun:{...snapshot,kind:'inventory',rows:[
        {...stock[1],currentQuantity:done?56:1,useQuantity:done?56:1,lockedQuantity:0}
      ]}}
      return fixture(path,params)
    },
    onRefresh(){posts++;return {state:'queued'}}
  })
  await click(page,/^库存总表/)
  await page.getByLabel('搜索库存').fill('TEST-1')
  assert.equal(posts,0)
  await page.getByText('按需采集',{exact:true}).click()
  await click(page,'立即采集吉客云库存')
  await visible(page,'已请求吉客云，等待采集任务启动。')
  await click(page,'工作台')
  await page.getByRole('button',{name:/^库存预警 0 个/}).waitFor()
  await page.goBack()
  await page.locator('td.so-available').filter({hasText:'56 件'}).waitFor()
  assert.equal(await page.getByLabel('搜索库存').inputValue(),'TEST-1')
  assert.equal(posts,1)
})

// No QR authorization, cloud call or Feishu send leaves the browser fixture.
const assistantOptions={agents:['ads','distribution'],analysis:true,byok:true,models:[
  {id:'builtin',configured:true},{id:'deepseek',label:'DeepSeek',configured:true,default_model:'test-cloud'},
  {id:'openai',label:'OpenAI',configured:true,default_model:'test-two'}
]}
const employeeRead=(path,params)=>path==='/api/session'?{...fixture(path,params),csrf:'isolated-test'}:fixture(path,params)
function tableReply(body){
  const query=body.query||{tool:'get_ad_report',args:{date:today,start:today},offset:0}
  return {answer:'已查到记录',tools:['get_ad_report'],model:body.model||'builtin',
    receipt:'ticket-'+query.args.date+'-'+query.offset,
    analysis:body.confirm_analysis?'云端分析 <script>danger</script>':undefined,
    detail:{card:{version:1,title:'千川消耗',query,source:'千川代理日报',latest:today,limit:1,total:2,
      filters:[{key:'start',type:'date',label:'开始日期'},{key:'date',type:'date',label:'截止日期',required:true}],
      columns:[{key:'name',label:'客户名称',type:'text'},{key:'value',type:'cents',label:'金额'}],
      metrics:[['已报',query.args.date]],rows:[{name:'客户 '+(query.offset+1),value:query.offset===0?12100:null}],
      chart:{label:'全域消耗',unit:'元',points:[['2026-12-14',321],['2026-12-15',null]]}
    }}}
}

for(const mobile of [false,true])test('正式包 · 个人助手'+(mobile?'手机':'桌面')+'表格改期翻页、明确自费分析和本人飞书回执',async t=>{
  const calls=[]
  const key='synthetic-personal-key'
  const page=await open(t,{mobile,read:employeeRead,employee(path,body,params){
    calls.push({path,body,params})
    if(path==='/api/employee/feishu')return {bound:true,enabled:true,eligible:true,name:'林＊',can_send:true}
    if(path==='/api/employee/feishu/send')return body?{status:'sending'}:{status:'accepted'}
    return body?tableReply(body):assistantOptions
  }})
  await click(page,'业务助手')
  const panel=workspacePage(page,'业务助手')
  await click(panel,'查 2026-12-14 消耗')
  await visible(panel,'客户 1')
  assert.equal(await panel.locator('svg.hx-qc-svg').count(),1)
  await panel.getByLabel('开始日期').fill('2026-12-12')
  assert.equal(await panel.getByRole('button',{name:'发到我的飞书'}).count(),0)
  await click(panel,'查询')
  await panel.getByRole('button',{name:'发到我的飞书'}).waitFor()
  assert.equal(calls.at(-1).body.query.args.start,'2026-12-12')
  await click(panel,'下一页')
  await visible(panel,'客户 2')
  await visible(panel,'—')
  await click(panel,'分析本页')
  await panel.getByLabel('API Key',{exact:true}).fill(key)
  await click(panel,'本次使用并返回查数')
  await click(panel,'分析本页')
  assert.ok(!JSON.stringify(calls).includes(key))
  await click(panel,'确认自费分析')
  await visible(panel,'云端分析 <script>danger</script>')
  assert.equal(await panel.locator('script').count(),0)
  const ai=calls.at(-1).body
  assert.equal(ai.model,'deepseek')
  assert.equal(ai.api_key,key)
  assert.equal(ai.receipt,'ticket-'+today+'-1')
  assert.ok(ai.confirm_self_pay&&ai.confirm_analysis)
  assert.ok(!JSON.stringify(ai).includes('客户 2'))
  assert.equal(ai.messages.length,1)
  await click(panel,'发到我的飞书')
  assert.equal(calls.filter(c=>c.path.endsWith('/send')).length,0)
  await click(panel,'确认发送')
  await panel.getByText(/等待飞书回执/).waitFor()
  assert.equal(await panel.getByText(/飞书已受理/).count(),0)
  await panel.getByText(/飞书已受理/).waitFor()
  const [queued,accepted]=calls.filter(c=>c.path.endsWith('/send'))
  assert.deepEqual(Object.keys(queued.body).sort(),['agent','confirm','query','receipt','request_id'])
  assert.equal(queued.body.confirm,true)
  assert.equal(queued.body.receipt,ai.receipt)
  assert.equal(accepted.params.get('request_id'),queued.body.request_id)
  assert.equal(JSON.stringify(calls).split(key).length,2)
  assert.equal(await page.evaluate(()=>JSON.stringify([localStorage,sessionStorage,history.state,document.body.innerText]).includes('synthetic-personal-key')),false)
  assert.ok(await panel.locator('.drawer-body').evaluate(el=>el.scrollWidth<=el.clientWidth))
  await click(panel,'返回上一页')
  await panel.waitFor({state:'hidden'})
  await click(page,'业务助手')
  await click(panel,'AI 设置')
  await visible(panel,'未填写')
  assert.equal(await panel.getByLabel('API Key',{exact:true}).inputValue(),'')
})

const reportPath='/api/report-delivery'
const reportRead=(path,params)=>path==='/api/session'
  ?{...employeeRead(path,params),desk_access:[reportPath],desk_writes:[reportPath]}
  :employeeRead(path,params)
const boundEmployee={enabled:true,eligible:true,bound:true,can_send:true,name:'王＊',stage:'bound'}
const reportDefaults={enabled:true,day:false,week:false,month:false,binding:'employee-link',revision:0,daily_status:null}

async function reportPage(t,delivery,{mobile=false,info=boundEmployee}={}){
  const page=await open(t,{mobile,read:reportRead,employee(path,body){
    if(path==='/api/assistant')return assistantOptions
    if(path==='/api/employee/feishu')return info
    if(path===reportPath)return delivery(body)
  }})
  await click(page,'业务助手')
  const panel=workspacePage(page,'业务助手')
  await click(panel,'我的飞书')
  return workspacePage(page,'我的飞书')
}

for(const mobile of [false,true])test('正式包 · 飞书日报订阅'+(mobile?'手机':'桌面')+'确认保存、核对回执和取消，不改周月选项',async t=>{
  const writes=[]
  let reads=0
  let state={...reportDefaults,month:!mobile,week:!mobile,revision:4}
  const panel=await reportPage(t,body=>{
    if(!body){reads++;return state}
    writes.push(body)
    state={...state,day:body.day,week:body.week,month:body.month,revision:body.revision+1,
      daily_status:body.day?{status:'waiting',day:today,message:'昨日数据尚未报齐。'}:null}
    return state
  },{mobile})
  const day=panel.getByLabel('每天 09:30 起收昨日消耗')
  const save=panel.getByRole('button',{name:'确认保存个人订阅'})
  assert.equal(await day.isChecked(),false)
  assert.ok(await save.isDisabled())
  await day.check()
  await click(panel,'撤销修改')
  assert.equal(await day.isChecked(),false)
  assert.deepEqual(writes,[])
  await day.check()
  await save.click()
  await visible(panel,'已保存个人订阅。')
  assert.equal(reads,2)
  assert.deepEqual(writes,[{day:true,week:!mobile,month:!mobile,binding:state.binding,revision:4,confirm:true}])
  await panel.getByText(/昨日数据尚未报齐/).waitFor()
  assert.ok(await panel.locator('.drawer-body').evaluate(el=>el.scrollWidth<=el.clientWidth))
  state.daily_status={status:'accepted',day:today,message:'飞书已受理，请到私聊查收。'}
  assert.equal(await panel.getByRole('button',{name:'刷新状态'}).count(),0)
  await panel.page().clock.fastForward(61000)
  await panel.getByText(/飞书已受理，请到私聊查收/).waitFor()
  assert.ok(!(await panel.innerText()).includes('已送达'))
  await day.uncheck()
  await click(panel,mobile?'确认取消全部订阅':'确认保存个人订阅')
  await visible(panel,mobile?'已取消全部千川报表订阅。':'已保存个人订阅。')
  assert.equal(await day.isChecked(),false)
  assert.equal(await panel.getByText(/飞书已受理/).count(),0)
  assert.equal(reads,4)
  assert.deepEqual(writes[1],{...writes[0],day:false,revision:5})
})

test('正式包 · 飞书日报订阅回读时绑定或版本变化、选项不一致，不能显示保存成功',async t=>{
  let state=reportDefaults
  const mismatches=[{binding:'changed'},{revision:6},{week:true}]
  let writes=0
  const panel=await reportPage(t,body=>{
    if(!body)return state
    const result={...reportDefaults,day:true,revision:1}
    state={...result,...mismatches[writes++]}
    return result
  })
  for(let i=0;i<mismatches.length;i++){
    await panel.getByLabel('每天 09:30 起收昨日消耗').check()
    await click(panel,'确认保存个人订阅')
    await panel.getByText(/飞书绑定或订阅已变化/).waitFor()
    assert.equal(await panel.getByText('已保存个人订阅。').count(),0)
    state=reportDefaults
    await click(panel,'重新核对')
    assert.equal(await panel.getByLabel('每天 09:30 起收昨日消耗').isChecked(),false)
  }
  assert.equal(writes,mismatches.length)
})

test('正式包 · 飞书未配置、个人推送未开启或日报服务禁用均不提供订阅操作',async t=>{
  let reads=0
  const disabled=()=>{reads++;return {enabled:false}}
  const setup=await reportPage(t,disabled,{info:{enabled:false,eligible:true,bound:false}})
  await setup.getByText(/扫码绑定即可在这里订阅千川昨日消耗/).waitFor()
  const personal=await reportPage(t,disabled,{info:{...boundEmployee,can_send:false}})
  await visible(personal,'个人推送尚未启用，请联系管理员检查应用机器人及发送权限。')
  assert.equal(reads,0)
  const service=await reportPage(t,disabled)
  await service.getByText(/定时推送暂不可用/).waitFor()
  assert.equal(reads,1)
  for(const panel of [setup,personal,service])assert.equal(await panel.getByRole('checkbox').count(),0)
})

test('正式包 · 飞书二维码在本机生成，核对码仅用于当前确认，解绑需要二次确认',async t=>{
  const actions=[]
  let started=false
  const reports=[]
  const page=await open(t,{read:reportRead,employee(path,body){
    if(path==='/api/assistant')return assistantOptions
    if(path===reportPath){reports.push(body);return reportDefaults}
    const info={enabled:true,eligible:true,bound:false,stage:'idle'}
    if(!body)return started?{...info,stage:'confirm',name:'王＊',confirmation:'nonce',expires_in:270}:info
    actions.push(body)
    if(body.action==='start'){
      started=true
      return {...info,stage:'waiting',expires_in:300,url:root+'/auth/employee/feishu/start?ticket='+'B'.repeat(43)}
    }
    if(body.action==='confirm')return {...info,bound:true,can_send:true,name:'王＊',stage:'bound'}
    return info
  }})
  await click(page,'设置')
  await click(workspacePage(page,'账号与数据'),'我的飞书')
  const panel=workspacePage(page,'我的飞书')
  await panel.getByText(/默认关闭，需本人勾选并保存/).waitFor()
  assert.deepEqual(reports,[])
  await click(panel,'扫码绑定飞书')
  await panel.getByRole('img',{name:'飞书个人绑定二维码'}).waitFor()
  assert.ok(!await panel.innerHTML().then(s=>s.includes('ticket=')))
  const code=panel.getByLabel(/6 位核对码/)
  await code.fill('00123')
  assert.ok(await panel.getByRole('button',{name:'确认绑定'}).isDisabled())
  await code.fill('001234')
  await click(panel,'确认绑定')
  await visible(panel,'已绑定')
  assert.equal(await panel.getByLabel('每天 09:30 起收昨日消耗').isChecked(),false)
  assert.deepEqual(reports,[null])
  assert.deepEqual(actions[1],{action:'confirm',confirmation:'nonce',match_code:'001234'})
  await click(panel,'解除绑定')
  await click(panel,'取消')
  assert.equal(actions.length,2)
  await click(panel,'解除绑定')
  await click(panel,'确认解除')
  await visible(panel,'未绑定')
  assert.deepEqual(actions[2],{action:'unbind'})
})

test('正式包 · 共享账号阻止个人绑定，未启用云端时可在本地查表',async t=>{
  const calls=[]
  const page=await open(t,{read:employeeRead,employee(path,body){
    calls.push({path,body})
    if(path==='/api/employee/feishu')return {enabled:false,eligible:false}
    return body?tableReply(body):{...assistantOptions,analysis:false}
  }})
  await click(page,'业务助手')
  const panel=workspacePage(page)
  await click(panel,'查 2026-12-14 消耗')
  await click(panel,'分析本页')
  await visible(panel,'当前账号或服务未启用云端分析')
  assert.equal(await panel.getByLabel('API Key',{exact:true}).count(),0)
  await click(panel,'对话查数')
  await click(panel,'发到我的飞书')
  await panel.getByText(/共享账号不能绑定/).waitFor()
  assert.equal(await panel.getByRole('button',{name:'扫码绑定飞书'}).count(),0)
  assert.equal(calls.filter(c=>c.body).length,1)
})

test('正式包 · 无广告权限时不诱导查询消耗，企业未接入时不给失效二维码',async t=>{
  const calls=[]
  const page=await open(t,{read:employeeRead,employee(path,body){
    calls.push({path,body})
    if(path==='/api/employee/feishu')return {enabled:false,eligible:true}
    return {...assistantOptions,ad_range:false}
  }})
  await click(page,'业务助手')
  const panel=workspacePage(page)
  await visible(panel,'直接查询 ERP 数据')
  assert.equal(await panel.getByRole('button',{name:/查 .* 消耗/}).count(),0)
  await panel.getByLabel('业务问题').fill('昨天的消耗')
  await click(panel,'查数')
  await visible(panel,'当前岗位未开通此项查询。')
  await click(panel,'我的飞书')
  await visible(panel,'需管理员接入飞书应用')
  assert.equal(await panel.getByRole('button',{name:'扫码绑定飞书'}).count(),0)
  assert.equal(calls.filter(c=>c.body).length,0)
})

for(const mobile of [false,true])test('共用布局 · '+(mobile?'窄屏':'桌面')+'键盘入口与工作区一致',async t=>{
  const page=await open(t,{mobile})
  await page.keyboard.press('Tab')
  const skip=page.getByRole('link',{name:'跳到主要内容'})
  assert.equal(await skip.evaluate(el=>el===document.activeElement && getComputedStyle(el).clipPath==='none'),true)
  const url=page.url()
  await page.keyboard.press('Enter')
  assert.equal(page.url(),url,'跳过导航不能改写 ERP 路由')
  assert.equal(await page.locator('#erp-main').evaluate(el=>el===document.activeElement),true)
  if(mobile){
    const targets=await page.locator('.erp-frame .bar button:visible').evaluateAll(els=>els.map(el=>el.getBoundingClientRect().height))
    assert.ok(targets.length>=3&&targets.every(h=>h>=44),String(targets))
  }
  await click(page,'财务')
  await page.getByText(/销售单不自动计作应收款/).waitFor()
  await click(page,'客户余额')
  await page.getByText(/尚未接入客户余额/).waitFor()
  assert.equal(await page.getByRole('button',{name:'客户余额',exact:true}).getAttribute('aria-pressed'),'true')
  assert.equal(await page.getByRole('navigation',{name:'财务视图'}).locator('[aria-current=page]').count(),1)
  await click(page,'全局搜索')
  const dialog=page.getByRole('dialog')
  await dialog.waitFor()
  await page.emulateMedia({reducedMotion:'reduce'})
  assert.ok(await dialog.evaluate(el=>parseFloat(getComputedStyle(el).animationDuration)<0.01))
  await page.keyboard.press('Escape')
  await dialog.waitFor({state:'hidden'})
  assert.equal(await page.getByRole('button',{name:'全局搜索',exact:true}).evaluate(el=>el===document.activeElement),true)
  const excess=await page.evaluate(()=>document.documentElement.scrollWidth-document.documentElement.clientWidth)
  assert.ok(excess<=1,'横向溢出 '+excess+' px')
  if(process.env.HEXU_HIG_SCREENSHOT_DIR)await page.screenshot({path:process.env.HEXU_HIG_SCREENSHOT_DIR+(mobile?'/finance-mobile.png':'/finance-desktop.png')})
})

test('正式包 · 官方素材只按同一账户范围和金额带入完整返点试算',async t=>{
  let calls=0
  const page=await open(t,{
    read:(path,params)=>{
      if(path==='/api/session')return {...fixture(path,params),role:'admin',can_manage_contracts:true,csrf:'isolated-test'}
      if(path==='/api/rebate-contracts')return {matched:true,customer_bps:50,source:'合成合同'}
      return fixture(path,params)
    },
    employee:(path,body)=>{
      assert.equal(path,'/api/ads/profit-preview')
      assert.equal(body.account_id,id)
      assert.equal(body.start,'2026-12-08')
      assert.equal(body.end,'2026-12-14')
      calls++
      return {complete:true,unresolved:0,scope_ids:calls===1?['9000000000000001']:[id],
        period:{spend:84000},material_summary:{total_cents:84000},material:420}
    }
  })
  await findBusiness(page,'0421')
  const main=page.locator('main')
  await click(main,'返点试算')
  await click(main,'核对官方素材明细')
  await visible(main,'官方明细与本次账户或消耗口径不一致，未采用')
  await visible(main.locator('.rb-profit'),'平台返点尚未算全')
  await click(main,'核对官方素材明细')
  await visible(main,'已核对本期官方逐素材消耗')
  await visible(main.locator('.rb-profit'),'¥10.50')
  assert.equal(calls,2)
})
