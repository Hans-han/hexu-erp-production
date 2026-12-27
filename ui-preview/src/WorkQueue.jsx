import React,{useEffect,useState} from 'react'
import {IconArrowUpRight} from '@tabler/icons-react'
import {canUseFinance,hasModule,restrictedPreview} from './moduleAccess.js'
import {useRead} from './liveApi.js'
import {money,number,Button} from './ui.jsx'

function useRefresh(path,event){
 const state=useRead(path,{auto:true})
 const {retry}=state
 useEffect(()=>{
  if(!path)return
  const refresh=()=>retry()
  window.addEventListener(event,refresh)
  return ()=>window.removeEventListener(event,refresh)
 },[path,event,retry])
 return state
}

// Shares the dashboard read. Only an authenticated finance desk can see the counter.
export function FinanceInbox({openDesk}){
 const summary=useRefresh('/api/sales-desk?view=invoice_summary','invoice-changed')
 const count=summary.data?.awaiting_receipt
 if(!Number.isInteger(count)||count<1||summary.stale||summary.error)return null
 return <button className="hx-invoice-inbox" type="button" aria-live="polite"
   title="打开财务待审核，签收后销售可查看进度"
   onClick={()=>openDesk('sales-desk',{initial:'pool',stage:'pending'})}>
   开票待签收 <strong>{number(count)}</strong>
 </button>
}

// The queue and the balance table must always show the same snapshot.
export function useHomeBalances(session,home){
 const enabled=home&&canUseFinance(session)&&hasModule(session,'collection')&&
   !restrictedPreview(session)&&session.desk_access?.includes('/api/collection-desk')
 const balances=useRefresh(enabled?'/api/collection-desk?view=balances':'','hexu:receivables')
 return enabled?balances:null
}

export default function WorkQueue({session,openDesk,balances,sales,ads}){
 const [expanded,setExpanded]=useState(false)
 const finance=sales&&!restrictedPreview(session)
 const pricing=finance&&session.desk_writes?.includes('/api/sales-desk')
 const day=session.today
 const invoices=useRefresh(finance?'/api/sales-desk?view=invoice_summary':'','invoice-changed')
 const orders=useRefresh(pricing?'/api/sales-desk?view=batch&summary=1&until='+day:'','invoice-changed')
 const monitors=useRefresh(ads?'/api/ad-monitor?kind=monitor&day='+day:'','hexu:ad-balance')
 const tasks=[],issues=[]
 const recentOnly=orders.data?.total>orders.data?.limit
 let waiting=false
 function check(enabled,result,label,valid){
  if(!enabled)return false
  if(result.loading){waiting=true;return false}
  if(result.error||!valid){issues.push([label,result.retry]);return false}
  return true
 }
 function task(label,count,unit,note,desk,context,urgent=false){
  if(count>0)tasks.push({label,count,unit,note,desk,context,urgent})
 }
 const rows=monitors.data?.rows
 const adsOK=check(ads,monitors,'广告余额',Array.isArray(rows))
 if(adsOK)task('余额不足两日',rows.filter(r=>r.alert===true).length,'户','按今日监控口径','ad-monitor',{status:'low'},true)
 const groups=balances?.data?.groups
 if(check(balances,balances,'应收',Array.isArray(groups)&&balances.data.access?.finance)){
  const total=k=>groups.reduce((n,g)=>n+g[k],0)
  task('逾期催款',total('late_count'),'笔',money(total('late_amount')),'collection-desk',{initial:'late'},true)
  task('应收待确认或复核',total('pending'),'笔','核对单据状态','collection-desk',{initial:'pending'})
 }
 const counts=invoices.data?.counts
 if(check(finance,invoices,'开票',counts)){
  for(const [stage,label] of [['blocked','开票异常'],['pending','待财务审核'],['ready','待开票'],['handoff','待回录']]){
   const group=counts[stage]
   const fresh=stage==='pending'&&invoices.data.awaiting_receipt
   if(group)task(label,group.count,'行',money(group.total)+(fresh?' · 待签收 '+number(fresh)+' 行':''),'sales-desk',{initial:'pool',stage},stage==='blocked'||!!fresh)
  }
 }
 if(check(pricing,orders,'订单核价',orders.data?.state==='ready'&&Array.isArray(orders.data.ids))){
  const {ids,total,limit}=orders.data
  task('待核价',ids.length,'行',total>limit?'仅最近 '+limit+' 行':'已同步订单','sales-desk',
    {initial:'batch',batchScope:{q:'',until:day,offset:0,ids:JSON.stringify(ids)}})
 }
 if(adsOK)task('余额待核实',rows.filter(r=>r.alert===null).length,'户','缺少余额或日报','ad-monitor',{status:'pending'})
 if(!finance&&!ads&&!balances)return null
 tasks.sort((a,b)=>Number(b.urgent)-Number(a.urgent))
 const limit=Math.max(4,tasks.filter(t=>t.urgent).length)
 const visible=expanded?tasks:tasks.slice(0,limit)
 return <section className="work-queue" aria-label="今日待办">
  <div className="between">
   <div className="row"><strong>今日待办</strong><span className="sub">{day}{recentOnly?' · 核价限最近 '+orders.data.limit+' 行':''}</span></div>
   {tasks.length>limit&&<Button kind="link" aria-expanded={expanded} onClick={()=>setExpanded(!expanded)}>
    {expanded?'收起待办':'另有 '+(tasks.length-limit)+' 项待办 · 展开'}
   </Button>}
  </div>
  {!!tasks.length&&<div className="work-actions">{visible.map(t=>
    <button key={t.label} type="button" className={t.urgent?'urgent':''} onClick={()=>openDesk(t.desk,t.context)}>
     <span>{t.label}<IconArrowUpRight size={15}/></span>
     <strong>{number(t.count)} <small>{t.unit}</small></strong>
     <small>{t.note}</small>
    </button>)}</div>}
  {waiting?<p role="status">正在核对待办…</p>:!tasks.length&&!issues.length&&<p>当前核对范围内没有待办。</p>}
  {!!issues.length&&<div role="status" className="row">以下数据暂时无法确认
   {issues.map(([name,retry])=><Button kind="link" key={name} onClick={retry}>重试 · {name}</Button>)}
  </div>}
 </section>
}
