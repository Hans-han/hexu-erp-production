// Run from ui-preview with node tests/adBalanceDOM.mjs. Uses only synthetic GET fixtures.
import assert from 'node:assert/strict'
import {setTimeout as wait} from 'node:timers/promises'
import React,{act} from 'react'
import {JSDOM} from 'jsdom'
import {createServer} from 'vite'

const sim=new JSDOM('<main></main>',{url:'http://localhost/',pretendToBeVisual:true})
for(const key of ['window','document','navigator','CustomEvent','Event','HTMLElement'])
 Object.defineProperty(globalThis,key,{value:sim.window[key],configurable:true})
globalThis.IS_REACT_ACT_ENVIRONMENT=true
sim.window.HTMLDialogElement.prototype.showModal=function(){this.setAttribute('open','')}
sim.window.HTMLDialogElement.prototype.close=function(){this.removeAttribute('open')}
const {createRoot}=await import('react-dom/client')
const vite=await createServer({server:{middlewareMode:true,ws:false,hmr:false},appType:'custom'})
const el=document.body
const root=createRoot(document.querySelector('main'))
const date='2026-12-25', start='2026-12-18',end='2026-12-24'
const row=(num,extra)=>({
 account_id:''+num,company_id:'C',customer:'测试客户',name:'测试账户 '+num,
 missing:[],latest:{},owned_days:7,reported_days:7,known_cents:70000,total_cents:70000,yesterday_cents:10000,previous_cents:10000,avg_cents:10000,
 balance_cents:19999,balance_source:'千川账户余额接口',fresh:true,alert:true,status:'不足两日',...extra
})
const report={day:date,today:date,latest:end,summary:{kind:'monitor',start,end,days:7,reported_days:7,missing_days:[]},
 rows:[row(1),row(2,{balance_cents:null,balance_source:'',fresh:false,alert:null,status:'缺单户余额',latest:{bid_balance_cents:123456}}),
 row(3,{balance_cents:20000,alert:false,status:'余额充足'})]}
try{
 const {bindSession}=await vite.ssrLoadModule('/src/liveApi.js')
 const {default:AdMonitor}=await vite.ssrLoadModule('/src/AdMonitor.jsx')
 bindSession('offline')
 globalThis.fetch=async(path,opts)=>{
  assert.equal(opts.method,'GET')
  assert.match(path,/^\/api\/ad-monitor\?/)
  return Response.json(report)
 }
 await act(async()=>{root.render(React.createElement(AdMonitor,{session:{today:date,desk_writes:[]},close(){},setAdPriority(){}}))})
 await act(async()=>{await wait(50)})
 const panel=el.querySelector('.balance-notice')
 assert.equal(panel?.dataset.tone,'urgent',el.textContent)
 assert.match(panel.textContent,/1 户余额不足 2 天/)
 assert.equal(el.querySelectorAll('.am-record[data-low=true]').length,1)
 await act(()=>panel.querySelector('[data-state=pending] button').click())
 assert.equal(el.querySelector('[aria-label=预警筛选]').value,'pending')
 assert.equal(el.querySelectorAll('.am-record').length,1)
 assert.match(el.querySelector('.am-record').textContent,/缺单户余额/)
 assert.equal(el.querySelectorAll('.am-record[data-low=true]').length,0)
 assert.match(el.querySelector('.am-record').textContent,/竞价参考/)
 const {default:Notice}=await vite.ssrLoadModule('/src/AdBalanceNotice.jsx')
 await act(()=>root.render(React.createElement(Notice,{runways:[{alert:null}]})))
 assert.equal(el.querySelector('.balance-notice').dataset.tone,'pending')
 assert.match(el.textContent,/不能判断余额是否充足/)
 assert.match(el.querySelector('[data-state=low]').textContent,/—/)
 console.log('广告监控入口：阈值边界、醒目条、待核过滤、参考钱包不判警均通过。')
}finally{
 await act(()=>root.unmount())
 await vite.close()
 sim.window.close()
}
