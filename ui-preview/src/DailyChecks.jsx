import React, {useState} from 'react'
import {Button} from './ui.jsx'
import {canUseFinance,hasModule} from './moduleAccess.js'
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

export default function DailyChecks({session,open,openDesk}){
 const admin=session.role==='admin'&&session.modules==null
 const sales=canUseFinance(session)&&session.desk_access?.includes('/api/sales-desk')
 const ads=session.agent_feed&&session.desk_access?.includes('/api/ad-monitor')
 const trial=admin&&session.localContext==='sample'&&session.trialSheets
 if(!admin&&!sales&&!ads)return null
 return <section className="daily-checks" aria-label="日常核对">
  <div className="daily-links">
   <strong>日常核对</strong>
   {sales&&session.desk_writes?.includes('/api/sales-desk')&&<Button onClick={()=>openDesk('sales-desk',{initial:'batch'})}>订单与价表</Button>}
   {ads&&<Button onClick={()=>openDesk('ad-monitor')}>千川日报核对</Button>}
   {sales&&<Button onClick={()=>openDesk('sales-desk',{initial:'report'})}>{hasModule(session,'collection')&&session.desk_writes?.includes('/api/sales-desk')?'发票与回款':'销售对账'}</Button>}
   {admin&&<Button onClick={()=>open('staff')}>员工与飞书</Button>}
   {admin&&<Button onClick={()=>open('settings')}>吉客云续采</Button>}
  </div>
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
