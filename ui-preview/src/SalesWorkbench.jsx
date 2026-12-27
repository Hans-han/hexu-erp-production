import React,{useState} from 'react'
import {IconArrowRight,IconArrowUpRight,IconBasket,IconChevronRight,IconFileInvoice,IconReceipt,IconListCheck,IconCoins,IconChecks,IconBox,IconTags,IconChartBar,IconFileText} from '@tabler/icons-react'
import {Button,money,number} from './ui.jsx'
import {canVisit} from './moduleAccess.js'
import {useRead} from './liveApi.js'
import {completedSales} from './liveFinance.js'
import {orderStatus} from './OrderSource.jsx'
import {invoiceStages,orderInvoiceEntry} from './SalesInvoiceStatus.jsx'
import OwnerOverview from './OwnerOverview.jsx'
import './salesWorkbench.css'
const FinanceCheck=React.lazy(()=>import('./CustomerPriceBook.jsx'))

const sales='/api/sales-desk?view='
const financeStages=[['pending','待审核'],['ready','待开票'],['handoff','待回录'],['blocked','异常申请']]
const orderPath=(day,review=false)=>sales+'source&until='+day+(review?'&pricing=review':'')
const count=(v,unit)=>Number.isSafeInteger(v)?number(v)+' '+unit:'—'

function Notice({request,label}){
 if(request.error)return <div role="alert" className="wb-note">{label}暂不可用 <Button kind="link" onClick={request.retry}>重试</Button></div>
 if(request.loading)return <div role="status" className="wb-note">正在读取{label}…</div>
 return null
}

function Metric({icon:Icon,label,value,note,onClick,tone='green'}){
 return <button type="button" className={'wb-metric wb-'+tone} onClick={onClick}>
   <span><Icon size={17}/>{label}<IconArrowUpRight size={15}/></span>
   <strong>{value}</strong>
   <small>{note}</small>
 </button>
}

function orderData(data){
 const s=data?.snapshot
 if(!s||!['ready','stale'].includes(s.state)||!Array.isArray(s.rows)||!Number.isSafeInteger(s.total))throw Error()
 return s
}

function Queue({request,openDesk,go,finance,review}){
 const snapshot=request.data
 const rows=snapshot?.rows.slice(0,finance?8:6)||[]
 const meta=useRead(finance&&rows.length?sales+'invoice_meta&ids='+encodeURIComponent(JSON.stringify(rows.map(r=>r.line_id))):'',{auto:true})
 const index=new Map([...(meta.data?.items||[]),...(meta.data?.unpriced||[])].map(r=>[r.line_id,r]))
 const full=()=>go({page:'trade',view:review?'pricing':'orders'})
 return <section className="panel wb-queue">
   <header className="panel-head"><h2>{review?'待复核明细':'销售明细'} {snapshot&&<span>{count(snapshot.total,'行')}</span>}</h2>
    <Button kind="link" onClick={full}>{review?'全部复核':'所有销售单'} <IconArrowRight size={15}/></Button></header>
   <Notice request={request} label="订单明细"/>
   {finance&&meta.error&&<Notice request={meta} label="开票与应收状态"/>}
   {snapshot?.state==='stale'&&<p className="wb-note">需更新原单后继续办理。</p>}
   {snapshot&&!rows.length&&snapshot.state==='ready'&&<div className="empty">{review?'暂无待复核商品行。':'暂无销售明细。'}</div>}
   {!!rows.length&&<div className="table-wrap"><table aria-label={review?'待复核订单':'订单财务进度'}>
    <thead><tr><th>商品 / 客户</th><th>原单金额</th>
    {finance?<><th>开票进度</th><th>应收进度</th></>:<th>需核对</th>}<th>操作</th></tr></thead>
    <tbody>{rows.map(r=>{
      const open=initial=>openDesk('sales-desk',{order:r,initial})
      const item=index.get(r.line_id)
      const entry=item?orderInvoiceEntry(r,item):null
      const cash=item?.payment
      const issues=r.review_issues||[]
      const progress=cash?.issue||cash?.excess>0?'待复核':cash?.bill?(cash.balance===0?'已结清':'未收 '+money(cash.balance)):
        cash?.can_confirm?'待确认':entry?.priced?'待核对':entry?'待核价':'—'
      return <tr key={r.line_id}>
       <td><button className="wb-order" onClick={()=>open('sale')} title={r.goods_name}>{item?.display?.name||r.goods_name||r.sku||'查看销售单'}</button>
        <small className="wb-subject" title={[r.client||r.distribution?.client||r.source_client,r.order_no,r.web_order_no].filter(Boolean).join(' · ')}>
          <span>{r.client||r.distribution?.client||r.source_client||'客户待核对'}</span><span>{r.order_no}</span>
        </small></td>
       <td><b>{money(r.sale_cents)}</b><small>{orderStatus(r)}</small></td>
       {finance?<><td><button className="wb-status" onClick={()=>open('invoice')} title="查看开票资料">{invoiceStages[entry?.stage]?.[0]||'—'}</button></td>
          <td><button className="wb-status" onClick={()=>open('receivable')} title="查看应收资料">{progress}</button></td></>:
         <td className="wb-issues">{issues.map(issue=><span key={issue}>{issue==='交易规格与商品规格不一致'?'交易与商品规格不一致':issue}</span>)}</td>}
       <td>{(issues.length>0||entry&&!entry.priced)&&!item?.need_lock?
         <Button kind="soft" onClick={()=>open('price')}>去核价</Button>:
         <Button kind="link" onClick={()=>open(cash?.can_confirm?'receivable':'sale')}>{cash?.can_confirm?'确认应收':'查看订单'}</Button>}</td>
      </tr>
    })}</tbody>
   </table></div>}
   {snapshot?.total>rows.length&&<Button kind="link" className="wb-all" onClick={full}>查看全部 {number(snapshot.total)} 行</Button>}
 </section>
}

function InvoiceProgress({invoices,openDesk}){
 return <section className="panel wb-invoice">
   <header className="panel-head"><h2>开票进度</h2><Button kind="link" onClick={()=>openDesk('sales-desk',{initial:'pool'})}>开票池 <IconArrowRight size={15}/></Button></header>
   <Notice request={invoices} label="开票进度"/>
   {financeStages.map(([stage,label])=>{
     const metric=invoices.data?.counts?.[stage]
     return <button className={'wb-line wb-'+stage} type="button" key={stage} onClick={()=>openDesk('sales-desk',{initial:'pool',stage})}>
       <i/>{label}<b>{count(metric?.count,'行')}</b><IconChevronRight size={15}/>
     </button>
   })}
   <footer><Button kind="soft" onClick={()=>openDesk('sales-desk',{initial:'bulk'})}><IconFileInvoice size={16}/> 批量开票</Button></footer>
 </section>
}

// Snapshot totals cover every page. The order list below is only a work preview.
// Never add customer funds, original sales and confirmed receivables together.
export default function SalesWorkbench({memory,go,openDesk,day,adsDay,balances,session,finance=false}){
 const [revision,refresh]=useState(0)
 React.useEffect(()=>{
   const changed=()=>refresh(n=>n+1)
   window.addEventListener('hexu:receivables',changed)
   window.addEventListener('invoice-changed',changed)
   return ()=>{window.removeEventListener('hexu:receivables',changed);window.removeEventListener('invoice-changed',changed)}
 },[])
 const options={auto:true,revision}
 const evidence=useRead('/api/trade/orders?source=jackyun&view=evidence&scope=all&group=status&until='+day,{...options,validate:completedSales})
 const review=useRead(orderPath(day,true),{...options,validate:orderData})
 const orders=useRead(finance?orderPath(day):'',{...options,validate:orderData})
 const invoices=useRead(sales+'invoice_summary',options)
 const localBalances=useRead(balances?'':'/api/collection-desk?view=balances',options)
 const pool=balances||localBalances
 const candidates=useRead(finance?'/api/collection-desk?view=candidates':'',options)
 const showOwner=!finance&&session.role==='admin'
 const groups=pool.data?.groups
 const balance=groups?.length&&groups.every(g=>Number.isSafeInteger(g.balance))?groups.reduce((v,g)=>v+g.balance,0):null
 const summary=evidence.data?.summary
 const complete=evidence.data?.completed
 const outdated=evidence.data?.state==='stale'||review.data?.state==='stale'
 const observed=evidence.data?.observed_at?.slice(0,16)
 const trade=view=>go({page:'trade',view})
 const salesDesk=initial=>openDesk('sales-desk',{initial})
 const collection=initial=>openDesk('collection-desk',{initial})
 const quick=finance?
  [[IconChecks,'应收确认',()=>collection('candidates')],[IconCoins,'未核销账单',()=>collection('unpaid')],[IconFileText,'销售对账表',()=>salesDesk('report')],[IconFileInvoice,'开票品名对应',()=>trade('alignment')]]:
  [[IconTags,'开票品名对应',()=>trade('alignment')],[IconBox,'商品与库存',()=>trade('stock')],[IconChartBar,'销售业绩',()=>trade('performance')],[IconCoins,'回款核销',()=>collection('unpaid')]]
 const shortcuts=<nav className="wb-links" aria-label="常用功能">{quick.map(([Icon,label,click])=>
     <button key={label} onClick={click}><Icon size={17}/>{label}<IconChevronRight size={14}/></button>)}</nav>
 return <div className={'wb stack'+(finance?' wb-finance':'')}>
   {showOwner&&<OwnerOverview {...{memory,session,day,adsDay,evidence,pool,invoices,go,openDesk}}/>}
   {!finance&&session.role!=='admin'&&<header className="page-heading">
     <div><h1>经营工作台</h1><p className="sub">吉客云订单快照{observed?' · '+observed:''}　原单只读{day!==session.today&&' · 下单截至 '+day}</p></div>
     <div className="row"><Button onClick={()=>go({page:'finance'})}>财务总览</Button>
      <Button kind="primary" onClick={()=>trade('orders')}>销售单 <IconArrowRight size={16}/></Button></div>
   </header>}
   {finance&&shortcuts}
   {finance&&session.role==='admin'&&session.localContext==='acceptance'&&!session.ad_scoped&&session.modules==null&&
     <React.Suspense fallback={null}><FinanceCheck go={canVisit(session,{page:'structure'})?go:null} observedAt={observed} cutoff={evidence.data?.coverage_end?.slice(0,16)}
       stale={evidence.data?.state==='stale'||evidence.data?.stale} start={evidence.data?.start?.slice(0,10)}
       end={evidence.data?.end&&[day,(evidence.data.coverage_end||evidence.data.end).slice(0,10)].sort()[0]}
       pending={invoices.data?.counts?.pending?.count} rehearsal={session.financeRehearsal} {...{openDesk,revision}}/></React.Suspense>}
   <div className="panel wb-metrics" role="group" aria-label={showOwner?'待办概览':'业务概览'}>
    {!showOwner&&<Metric icon={IconBasket} label="商品销售金额" value={money(summary?.sale_cents)}
      note={summary?count(summary.orders,'单')+' · '+count(summary.lines,'行')+' · 含未完成订单':'吉客云原单'} onClick={()=>trade('orders')}/>}
    {finance?<Metric icon={IconChecks} label="应收待确认" value={candidates.data?.warning?'—':count(candidates.data?.total,'行')}
      note={candidates.data?.warning?'原单待核对':'已核价的候选明细'} tone="jade" onClick={()=>collection('candidates')}/>:
      !showOwner&&<Metric icon={IconChecks} label="已完成销售金额" value={money(complete?.sale_cents)} tone="jade"
        note={complete?count(complete.orders,'单')+' · 不代表已收款':'按订单状态统计'} onClick={()=>go({page:'finance'})}/>}
    <Metric icon={IconListCheck} label="待复核" value={review.data?.state==='ready'?count(review.data.total,'行'):'—'}
      tone="amber" note="核价与进项" onClick={()=>trade('pricing')}/>
    {!showOwner&&<Metric icon={IconReceipt} label="可催未收" value={Number.isSafeInteger(balance)?money(balance):'—'}
      note={!groups?.length?'以已确认应收为准':'应收池 · 当前累计'} onClick={()=>collection('unpaid')}/>}
   </div>
   {[evidence,pool,finance&&candidates,finance&&review].map((req,i)=>req?.error?<Notice key={i} request={req} label={['销售汇总','应收池','应收候选','复核清单'][i]}/>:null)}
   {outdated&&<p className="wb-note" role="status">当前展示历史金额。销售快照过期，待复核统计已暂停。</p>}
   {finance&&<p className="sub wb-tip">销售原单仅供核对。已完成的商品行核价后，可分别确认应收、申请开票或登记免票。</p>}
   {!finance&&shortcuts}
   <div className="wb-grid">
     <Queue request={finance?orders:review} {...{go,openDesk,finance}} review={!finance}/>
     <InvoiceProgress {...{invoices,openDesk}}/>
   </div>
 </div>
}
