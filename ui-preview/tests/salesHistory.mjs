// Isolated end-user workflow, all requests intercepted locally. No external calls.
import assert from 'node:assert/strict'
import {after,before,test} from 'node:test'
import {existsSync} from 'node:fs'
import {build} from 'esbuild'
import {chromium} from 'playwright-core'

let browser,js,css
const origin='https://erp.invalid'
const button=(p,name)=>p.getByRole('button',{name,exact:true})
before(async()=>{
  const {outputFiles}=await build({bundle:true,write:false,format:'iife',outdir:'out',
    define:{'process.env.NODE_ENV':'"production"'},
    stdin:{loader:'jsx',resolveDir:process.cwd(),contents:[
      "import React from 'react';import {createRoot} from 'react-dom/client'",
      "import {bindSession} from './src/liveApi.js'",
      "import './src/styles.css';import {LiveTrade} from './src/LiveTrade.jsx'",
      "bindSession('session-only')",
      "const session={role:window.testRole,today:'2026-12-18',username:'qa',desk_access:['/api/sales-desk']}",
      "createRoot(document.querySelector('main')).render(<LiveTrade session={session} day={session.today} route={{view:'orders'}}/>)"
    ].join('\n')}})
  js=outputFiles.find(x=>x.path.endsWith('.js')).text
  css=outputFiles.find(x=>x.path.endsWith('.css')).text
  const mac='/Applications/Google Chrome.app/Contents/MacOS/Google Chrome'
  browser=await chromium.launch({executablePath:process.env.PLAYWRIGHT_CHROMIUM_EXECUTABLE_PATH||
    (!process.env.CI&&existsSync(mac)?mac:undefined)})
})
after(async()=>browser?.close())

async function fixture(t,{role='admin',width=1024}={}){
  const p=await browser.newPage({viewport:{width,height:844},locale:'zh-CN',serviceWorkers:'block'})
  const errors=[],reads=[]
  t.after(async()=>{
    await p.close()
    assert.deepEqual(errors,[])
  })
  p.setDefaultTimeout(3500)
  p.on('pageerror',e=>errors.push(e.message))
  const start='2026-11-11 12:00:00',end='2026-12-17 18:00:00'
  const base={start,end,source:'jackyun',state:'ready',total:1,offset:0,limit:25,next_offset:null,observed_at:end}
  const row={order_no:'JY001',line_id:'line1',sku:'0001',goods_name:'核验商品',
    ordered_at:start,status:'9090',qty:2,sale_cents:3500,allocated_cents:null,amount_cents:1500}
  await p.route('**/*',async route=>{
    const req=route.request(),url=new URL(req.url())
    if(url.href===origin+'/')return route.fulfill({contentType:'text/html',body:'<!doctype html><meta charset=utf-8><main></main>'})
    if(req.method()!=='GET'||!['/api/sales-desk','/api/trade/orders'].includes(url.pathname)){
      errors.push(req.url());return route.abort()
    }
    const {view,order_no:order,until}=Object.fromEntries(url.searchParams)
    const data={...base,view,order_no:order}
    if(view==='settlement'||view==='history'){
      reads.push([view,order])
      if(!order||role!=='admin')errors.push('unscoped')
      const found=order==='JY001'
      if(view==='settlement'){
        const doc={order_nos:[order],settle_no:'SET-001',status:'已审核',amount_cents:1234,created_at:start,
          settled_at:null,audited_at:end,document_at:null}
        return route.fulfill({json:{...data,sync_error:null,source_total:1,total:found?1:0,explicit_total:false,
          unlinked_total:0,rows:found?[doc]:[]}})
      }
      return route.fulfill({json:{...data,match:found?'found':'missing',total:found?1:null,modified_at:found?end:null,
        gap_count:1,gaps:[{start,end}],rows:found?[row]:[]}})
    }
    const snapshot={...base,until,rows:[row],order_count:1}
    await route.fulfill({json:role==='admin'?snapshot:{snapshot}})
  })
  await p.goto(origin)
  await p.evaluate(r=>{window.testRole=r},role)
  await p.addStyleTag({content:css})
  await p.addScriptTag({content:js})
  await button(p,'JY001').waitFor()
  return {p,reads}
}

test('employee checks exact history, settlement and unknowns in a narrow drawer',async t=>{
  const {p,reads}=await fixture(t,{width:390})
  await button(p,'JY001').click()
  await button(p,'按本单查历史与结算').click()
  const dialog=p.getByRole('dialog',{name:'历史销售与结算'})
  await dialog.getByText('SET-001').waitFor()
  await dialog.getByText('¥12.34',{exact:true}).waitFor()
  await dialog.getByText(/有 1 段未覆盖/).waitFor()
  assert.equal(await button(dialog,'清除筛选').count(),0)
  assert(await dialog.locator('.drawer-body').evaluate(x=>x.scrollWidth<=x.clientWidth+1))
  await dialog.getByLabel('历史销售单号').fill('JY002')
  assert.equal(await dialog.getByText('SET-001').count(),0)
  await button(dialog,'核对本单').click()
  await dialog.getByText(/已归档区间未匹配/).waitFor()
  await dialog.getByText(/接口未提供完整总数/).waitFor()
  assert.deepEqual(reads.sort(),[['history','JY001'],['history','JY002'],['settlement','JY001'],['settlement','JY002']])
  await button(dialog,'返回销售单').click()
  assert.equal(await button(p,'查历史与结算').count(),1)
})

test('restricted sales desk omits history and settlement',async t=>{
  const {p,reads}=await fixture(t,{role:'operations'})
  assert.equal(await button(p,'查历史与结算').count(),0)
  await button(p,'JY001').click()
  assert.equal(await button(p,'按本单查历史与结算').count(),0)
  assert.deepEqual(reads,[])
})
