import React, {useState} from 'react'
import {Button} from './ui.jsx'
import {canUseFinance,hasModule,restrictedPreview,sharedAdmin} from './moduleAccess.js'
import WorkQueue from './WorkQueue.jsx'
import './dailyChecks.css'

function Example({sheet,label,text,tip}){
 const [message,set]=useState('')
 function save(){
  const link=document.createElement('a')
  link.href=URL.createObjectURL(new Blob(['\uFEFF',text],{type:'text/csv;charset=utf-8'}))
  link.download='模拟客户价表.csv'
  document.body.append(link)
  link.click()
  link.remove()
  setTimeout(()=>URL.revokeObjectURL(link.href),2000)
 }
 async function copy(){
  try{
   await navigator.clipboard.writeText(text)
   set('已复制，打开对应功能后粘贴。')
  }catch{set('请选中上方内容，按 ⌘C 或 Ctrl+C 复制。')}
 }
 return <div>
  <strong>{label}</strong>
  <p>{tip}</p>
  <textarea rows="3" readOnly aria-label={label} value={text} onFocus={e=>e.target.select()}/>
  <Button onClick={sheet==='price'?save:copy}>{sheet==='price'?'下载模拟价表':'复制'+label}</Button>
  {message&&<span role="status">{message}</span>}
 </div>
}

export default function DailyChecks({session,open,openDesk,balances,go,full,feishu}){
 const [more,showMore]=useState(false)
 const toggle=React.useRef(null)
 const canOpenOrders=full&&session.desk_writes?.includes('/api/sales-desk')
 const admin=session.role==='admin'&&session.modules==null
 const sales=canUseFinance(session)&&session.desk_access?.includes('/api/sales-desk')
 const ads=session.agent_feed&&session.desk_access?.includes('/api/ad-monitor')
 const trial=admin&&session.localContext==='sample'&&session.trialSheets
 const extra=admin||sales||ads||(full&&feishu)
 if(!extra&&!balances&&!full)return null
 return <section className="daily-checks" aria-label="日常核对" onKeyDown={e=>{
  if(e.key==='Escape'&&more){showMore(false);toggle.current?.focus()}
 }}>
  <header className="page-heading">
   {full?<h1>经营工作台</h1>:<h2>日常核对</h2>}
   <div className="row">
    {canOpenOrders&&<Button kind="primary" onClick={()=>go({page:'trade',view:'orders'})}>销售单</Button>}
    {canOpenOrders&&sales&&!restrictedPreview(session)&&<Button onClick={()=>openDesk('sales-desk',{initial:'pool'})}>开票池</Button>}
    {extra&&<button type="button" className="btn btn-plain" ref={toggle} aria-controls="home-tools"
      aria-expanded={more} onClick={()=>showMore(!more)}>{more?'收起操作':'更多操作'}<span aria-hidden="true">{more?'⌃':'⌄'}</span></button>}
   </div>
  </header>
  {extra&&<div className="daily-links" id="home-tools" hidden={!more}>
   {sales&&session.desk_writes?.includes('/api/sales-desk')&&<Button onClick={()=>openDesk('sales-desk',{initial:'batch'})}>订单与价表</Button>}
   {sales&&session.desk_writes?.includes('/api/sales-desk')&&<Button className="nr-mobile-entry" onClick={()=>openDesk('sales-desk',{initial:'names'})}>商品品名映射</Button>}
   {ads&&<Button onClick={()=>openDesk('ad-monitor')}>千川日报核对</Button>}
   {sales&&<Button onClick={()=>openDesk('sales-desk',{initial:'report'})}>{hasModule(session,'collection')&&session.desk_writes?.includes('/api/sales-desk')?'发票与回款':'销售对账'}</Button>}
   {full&&feishu&&<Button onClick={()=>open('feishu')}>{sharedAdmin(session)?'飞书日报 · 需个人账号':'订阅飞书日报'}</Button>}
   {admin&&<Button onClick={()=>open('staff')}>员工与飞书</Button>}
   {admin&&<Button onClick={()=>open('settings')}>吉客云续采</Button>}
  </div>}
  <WorkQueue {...{session,openDesk,balances,sales,ads}}/>
  {trial&&<details>
   <summary>专项验收样表 · {trial.day} · 仅限当前临时账套</summary>
   <div className="daily-examples">
    <Example sheet="price" label="客户价表" text={trial.price}
     tip="下载后在订单与价表中上传。两行各 3 件，合计 156 元。重复上传应识别为已核价。"/>
    <Example sheet="ads" label="千川日报" text={trial.ads}
     tip="按昨日日期逐户核对。3 个客户，全域消耗 36,322 元，标准推广 300 元，两项分别列示。"/>
    <Example sheet="bank" label="银行流水" text={trial.bank}
     tip="模拟单 SIM-0001 已开票并收到 78 元。粘贴后核对流水与票号，再改成 77 元检查差异。"/>
   </div>
   <p>员工与飞书可查未绑定原因。吉客云页面包含模拟截止日期，仅供预检。本地不会发送消息或修改线上采集计划。</p>
  </details>}
 </section>
}
