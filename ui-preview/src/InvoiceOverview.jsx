import React,{useEffect} from 'react'
import {IconClipboardCheck,IconFileInvoice,IconInbox,IconAlertTriangle,IconReceipt,IconArrowUpRight} from '@tabler/icons-react'
import {money,number,Button} from './ui.jsx'
import {useRead} from './liveApi.js'
import './invoiceOverview.css'

const cards=[
 ['pending','待审核',IconClipboardCheck,'#996318','#fff4db'],
 ['ready','待开票',IconFileInvoice,'#086957','#def5ec'],
 ['handoff','待回录',IconInbox,'var(--erp-green-action)','var(--erp-green-wash)'],
 ['blocked','异常申请',IconAlertTriangle,'#ae402e','#fff0ec'],
 ['month','本月已开票',IconReceipt,'#146352','#e6f5ef']
]
export function InvoiceCards({data,active,select}){
 return <nav className="io-cards" aria-label="开票管理汇总">
  {cards.map(([key,label,Icon,color,bg])=>{
    const month=key==='month'
    const metric=month?data.month_issued:data.counts[key]
    return <button key={key} type="button" aria-pressed={active===key} disabled={!metric}
      style={{'--accent':color,'--wash':bg}} onClick={()=>select(key)}>
      <span><i><Icon size={18}/></i>{label}<IconArrowUpRight size={15}/></span>
      <strong>{metric?number(metric.count):'—'} <small>{month?'张':'行'}</small></strong>
      <b>{money(metric?.total)}</b>
    </button>
  })}
 </nav>
}
export default function InvoiceOverview({openDesk}){
 const {data,loading,error,retry}=useRead('/api/sales-desk?view=invoice_summary',{auto:true})
 useEffect(()=>{
   const update=()=>retry()
   window.addEventListener('invoice-changed',update)
   return ()=>window.removeEventListener('invoice-changed',update)
 },[retry])
 const open=stage=>openDesk('sales-desk',{initial:'pool',stage})
 return <section className="panel io-summary">
  <div className="between"><h2>开票管理</h2><Button kind="link" onClick={()=>open('all')}>全部申请 →</Button></div>
  {loading?<p className="sub">正在汇总开票申请…</p>:error||!data?.counts?<p role="alert">开票统计暂不可用。<Button onClick={retry}>重试</Button></p>:
   <><InvoiceCards data={data} select={open}/>
   <p className="sub">全账套 · 前四项按商品行和销售净额统计，与下方订单搜索无关。本月按实票回录日汇总，含重开，未扣红字。</p></>}
 </section>
}
