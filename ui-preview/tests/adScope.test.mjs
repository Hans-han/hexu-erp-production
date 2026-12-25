import assert from 'node:assert/strict'
import test from 'node:test'
import {createRequire} from 'node:module'
import {fileURLToPath} from 'node:url'
import {resolveObjectURL} from 'node:buffer'
import {JSDOM} from 'jsdom'
import {build} from 'esbuild'
import React,{act,createElement as h} from 'react'

test('从客户清单进监控、周报、月报和下载，始终排除转户及同名不同主体',async()=>{
  const src=fileURLToPath(new URL('../src/',import.meta.url))
  const bundle=await build({
    stdin:{contents:"export {default as Monitor} from './AdMonitor.jsx';export {WorkspaceContext} from './ui.jsx'",resolveDir:src},
    platform:'node',format:'cjs',bundle:true,write:false,external:['react','react-dom','@tabler/icons-react','chart.js'],
    loader:{'.css':'empty'},
    plugins:[{name:'isolated-period-read',setup(b){
      b.onLoad({filter:/liveApi\.js$/},()=>({contents:`
        export const useRead=url=>({data:globalThis.reportFixture(url),retry:()=>{}})
        export const post=()=>{throw Error('unexpected write')}
        export const api=()=>{throw Error('unexpected read')}`}))
    }}]
  })
  const mod={exports:{}}
  new Function('module','exports','require',bundle.outputFiles[0].text)(mod,mod.exports,createRequire(import.meta.url))
  const {Monitor,WorkspaceContext}=mod.exports
  const dom=new JSDOM('<main></main>',{pretendToBeVisual:true})
  const w=dom.window,day='2026-12-24'
  const stable={customer:'甲企业',company_id:'77',account_id:'123',name:'有效账户',known_cents:2000,reported_days:7,
    total_cents:2000,missing:[],latest:{},alert:null,changed:false}
  const rows=[stable,{...stable,name:'已转户',account_id:'456',known_cents:9000,changed:true},
    {...stable,name:'同名其他主体',account_id:'789',company_id:'88'}]
  const session={today:day,role:'viewer',username:'sample',desk_writes:[]}
  const scope={scopeOwners:rows.map(r=>[r.account_id,'77']),scopeIds:rows.map(r=>r.account_id),
    companyId:'77',client:'甲企业',scopeLabel:'甲企业'}
  let csv
  const old={window:globalThis.window,document:globalThis.document,IS_REACT_ACT_ENVIRONMENT:globalThis.IS_REACT_ACT_ENVIRONMENT,
    reportFixture:globalThis.reportFixture,setTimeout:globalThis.setTimeout}
  Object.assign(globalThis,{window:w,document:w.document,IS_REACT_ACT_ENVIRONMENT:true,
    setTimeout:(fn,delay,...rest)=>{
      const timer=old.setTimeout(fn,delay,...rest)
      if(delay===30000)timer.unref()
      return timer
    },
    reportFixture:url=>({day,today:day,rows,summary:{kind:new URL(url,'https://local.invalid').searchParams.get('kind'),
      start:'2026-12-01',end:'2026-12-23',days:23,missing_days:[]}})})
  w.HTMLAnchorElement.prototype.click=function(){
    csv=resolveObjectURL(this.href).text()
    URL.revokeObjectURL(this.href)
  }
  const {createRoot}=await import('react-dom/client')
  const root=createRoot(w.document.querySelector('main'))
  const click=label=>act(async()=>[...w.document.querySelectorAll('button')].find(b=>b.textContent.includes(label)).click())
  try{
    await act(async()=>root.render(h(WorkspaceContext.Provider,{value:{guard:{current:null},back:()=>{}}},
      h(Monitor,{session,day,close:()=>{},...scope}))))
    for(const tab of ['余额预警','上周周报','上月月报']){
      await click(tab)
      const main=w.document.querySelector('main').textContent
      assert.match(main,/归属待核 2 户/)
      assert.match(main,/全域已报小计¥20\.00/)
      assert.doesNotMatch(main,/已转户|同名其他主体/)
      csv=null
      await click('导出筛选结果')
      assert.match(await csv,/有效账户/)
      assert.doesNotMatch(await csv,/已转户|同名其他主体/)
    }
    await click('查看全部授权账户')
    assert.equal(w.document.querySelectorAll('.am-record').length,3)
  }finally{
    await act(async()=>root.unmount())
    dom.window.close()
    Object.assign(globalThis,old)
  }
})
