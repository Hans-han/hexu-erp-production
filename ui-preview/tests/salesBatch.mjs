// Standalone finance workflow using an isolated sales-desk fixture.
import assert from 'node:assert/strict'
import {after,before,test} from 'node:test'
import {existsSync} from 'node:fs'
import {build} from 'esbuild'
import {chromium} from 'playwright-core'

let browser,js,css
const origin='https://erp.invalid'
const button=(p,name)=>p.getByRole('button',{name,exact:true})
const field=(p,name)=>p.getByLabel(name,{exact:true})
before(async()=>{
  const {outputFiles}=await build({bundle:true,write:false,format:'iife',outdir:'out',
    define:{'process.env.NODE_ENV':'"production"'},
    stdin:{loader:'jsx',resolveDir:process.cwd(),contents:[
      "import React from 'react';import {createRoot} from 'react-dom/client'",
      "import {bindSession} from './src/liveApi.js'",
      "import './src/styles.css';import SalesDesk from './src/SalesDesk.jsx'",
      "bindSession('session-only')",
      "const session={agent_feed:true,role:'finance',today:'2026-12-02',username:'qa',desk_writes:['/api/sales-desk']}",
      "createRoot(document.querySelector('main')).render(<SalesDesk session={session}/>)"
    ].join('\n')}})
  js=outputFiles.find(x=>x.path.endsWith('.js')).text
  css=outputFiles.find(x=>x.path.endsWith('.css')).text
  const mac='/Applications/Google Chrome.app/Contents/MacOS/Google Chrome'
  browser=await chromium.launch({executablePath:process.env.PLAYWRIGHT_CHROMIUM_EXECUTABLE_PATH||
    (!process.env.CI&&existsSync(mac)?mac:undefined)})
})
after(async()=>browser?.close())

async function fixture(t,{missing=false,tampered=false,width=1024}={}){
  const p=await browser.newPage({viewport:{width,height:844},locale:'zh-CN',serviceWorkers:'block'})
  const calls=[],errors=[],reads=[]
  t.after(async()=>{
    const fit=await p.evaluate(()=>[...document.querySelectorAll('.drawer-body,.sb-panel,.sb-rows article')].every(x=>x.scrollWidth<=x.clientWidth+1))
    await p.close()
    assert(fit,'drawer should fit without horizontal scrolling')
    assert.deepEqual(errors,[])
  })
  p.setDefaultTimeout(3500)
  p.on('pageerror',e=>errors.push(e.message))
  const row={order_no:'TX001',line_id:'A',signature:'A1',source_signature:'src-A',sku:'000123',goods_name:'核价专用商品',
    ordered_at:'2026-11-30 12:00:00',status:'9090',qty:3,sale_cents:3500,client:'',brand:'',platform:'',block:'',registered:null}
  if(!missing)Object.assign(row,{client:'甲',brand:'品牌A',platform:'渠道A'})
  const rows=[row,{...row,line_id:'B',signature:'B1',source_signature:'src-B',order_no:'TX002'},{...row,line_id:'C',order_no:'TX003',block:'赠品，需单独核对'}]
  const plan={client:'甲',sku:'000123',starts:'2026-11-30',ends:'2026-11-30',supply:800,sale:1000}
  const data={version:1,rights:{source:true,edit:true,finance:true},
    platforms:['渠道A'],plans:missing?[]:[plan,{...plan,starts:'',ends:'',sale:3000}],
    snapshot:{state:'ready',total:3,limit:50,offset:0,rows,start:'2026-11-30',end:'2026-12-02'}}
  await p.route('**/*',async route=>{
    const req=route.request(),url=new URL(req.url())
    if(url.href===origin+'/')return route.fulfill({contentType:'text/html',body:'<!doctype html><meta charset=utf-8><main></main>'})
    if(req.headers()['x-csrf-token']!=='session-only'||url.pathname!=='/api/sales-desk'){
      errors.push(req.url());return route.abort()
    }
    if(req.method()==='GET'){
      reads.push(Object.fromEntries(url.searchParams))
      return route.fulfill({json:{...data,rows:[]}})
    }
    const body=req.postDataJSON()
    calls.push(body)
    for(const r of rows){
      const registered=body.rows.find(b=>b.line_id===r.line_id)
      if(registered)r.signature+='-new'
      if(registered)r.registered={...registered,sale:tampered?1:registered.sale}
    }
    return route.fulfill({json:{ok:true,version:++data.version}})
  })
  await p.goto(origin)
  await p.addStyleTag({content:css})
  await p.addScriptTag({content:js})
  await p.locator('.desk-navigation summary').click()
  await button(p,'批量核价').click()
  await button(p,'全选本页可核价行').click()
  return {p,calls,reads}
}

test('粘贴不同客户，只预填本页，选中指定行后核价并回查',async t=>{
  const {p,calls}=await fixture(t,{missing:true,width:360})
  await p.getByText(/本页待补归属 2 行/).click()
  const paste=field(p,'粘贴归属表')
  await paste.fill('BAD\t000123\t乙\t品牌A\t渠道A')
  await button(p,'匹配并预览').click()
  await p.getByText(/不在本页待补清单/).waitFor()
  await paste.fill('TX001\t000123\t乙\t品牌A\t渠道A\nTX002\t000123\t甲\t品牌A\t渠道A')
  await button(p,'匹配并预览').click()
  await p.getByText(/已按表格预填 2 行/).waitFor()
  assert.equal(calls.length,0)
  await field(p,'选择 TX002 000123').uncheck()
  await field(p,'供货单价（元）').fill('8')
  await field(p,'对下销售单价（元）').fill('10')
  await field(p,'核价依据').fill('测试价目')
  await p.getByLabel(/已逐行核对/).check()
  await button(p,'确认核价 1 行').click()
  await p.getByText(/已回查 1 行核价/).waitFor()
  assert.deepEqual(calls[0].rows.map(r=>[r.client,r.line_id]),[['乙','A']])
})

test('根据下单日匹配活动价，保存后读回，跳到旧月份对账',async t=>{
  const {p,calls,reads}=await fixture(t)
  assert(await field(p,'选择 TX003 000123').isDisabled())
  const save=button(p,'确认核价 2 行')
  assert(await save.isDisabled())
  await p.getByLabel(/已逐行核对/).check()
  await save.click()
  await p.getByText('已回查 2 行核价 · 对下销售额 ¥60.00',{exact:true}).waitFor()
  assert.equal(calls.length,1)
  assert.equal(calls[0].action,'batch_price')
  assert.deepEqual(calls[0].rows.map(r=>r.sale),[1000,1000])
  assert.equal(reads.filter(r=>r.view==='batch').length,2)
  await button(p,'查看 2026-11 对账单').click()
  await p.getByText('当前范围内没有已核价的销售明细').waitFor()
  assert.equal(reads.at(-1).end,'2026-11-30')
})
test('移动端补齐归属、手填单价、修改后重新确认，阻断回查不一致',async t=>{
  const {p,calls}=await fixture(t,{missing:true,tampered:true,width:360})
  for(const [key,value] of [['下游客户','甲'],['品牌','品牌A'],['销售平台','渠道A'],
    ['供货单价（元）','10.32'],['对下销售单价（元）','15.68'],['核价依据','补充协议']])await field(p,key).fill(value)
  const confirm=p.getByLabel(/已逐行核对/)
  await confirm.check()
  await field(p,'对下销售单价（元）').fill('15.69')
  assert(!(await confirm.isChecked()))
  await confirm.check()
  await button(p,'确认核价 2 行').click()
  await p.getByText(/无法逐行复查/).waitFor()
  assert.equal(calls[0].rows[0].sale,1569)
  assert.equal(calls[0].rows[0].supply,1032)
  assert.equal(calls[0].note,'补充协议')
  assert.equal(await p.getByText(/已回查/).count(),0)
})
