import React,{useEffect,useMemo,useState} from 'react'
import {IconCalendarEvent,IconReceipt,IconTruckDelivery,IconAdjustmentsHorizontal,IconArrowRight} from '@tabler/icons-react'
import {useRead,post} from './liveApi.js'
import {Button,Drawer,Modal} from './ui.jsx'
import {invoiceStages,invoiceNeeds} from './SalesInvoiceStatus.jsx'
import {hasModule} from './moduleAccess.js'
import SmartSelect from './SmartSelect.jsx'
import './salesFollow.css'

const endpoint='/api/sales-desk'
const pageSize=15
const active=r=>r.task&&!r.task.done
const stage=r=>r.need==='none'?'exempt':r.stage
const missingQuote=r=>r.quote_state==='无对应商品报价'
const unmaintainedQuote=r=>r.quote_state==='客户无报价'
const unsureQuote=r=>['报价待核','多份报价'].includes(r.quote_state)
const review=r=>!r.void&&['1010','1020'].includes(r.status)
const invoiceReturned=r=>!r.void&&stage(r)==='returned'
export function exceptionLabels(r,check){
 return [r.status==='1010'&&review(r)&&'待审核',r.status==='1020'&&review(r)&&'审核中',
  check&&!r.void&&r.variance&&'价差',check&&!r.void&&missingQuote(r)&&'缺报价',
  check&&!r.void&&unsureQuote(r)&&'报价待核',invoiceReturned(r)&&'开票退回'].filter(Boolean)
}
const nextDay=day=>new Date(Date.parse(day+'T00:00:00Z')+86400000).toISOString().slice(0,10)

export function Edit({item:r,today,close,saved,version,invoice}){
 const [note,setNote]=useState(r.task?.note||'')
 const [due,date]=useState(r.task?.due||today)
 const [need,select]=useState(r.need)
 const [busy,sending]=useState(false),[error,fail]=useState('')
 async function save(done){
  if(busy)return
  sending(true)
  try{
   const body=invoice?{action:'invoice_need',invoice_need:need,invoice_token:r.invoice_token,version}:
    {action:'sales_follow',note:note.trim(),due,done,signature:r.signature,revision:r.task?.revision||0}
   await post(endpoint,{...body,line_id:r.line_id})
   saved(invoice?'已更新开票需求，未提交开票申请':done?'跟进已完成':'下次跟进 · '+due)
  }catch(e){fail(e.message);sending(false)}
 }
 const title=invoice?'确认开票需求':active(r)?'更新跟进':'安排跟进'
 return <Modal title={title} onClose={()=>!busy&&close()} className="sf-edit">
  <div className="stack">
   <h2>{title}</h2>
   <div><strong>{r.goods_name}</strong><p className="sub">{r.client||'客户待确认'} · {r.order_no}</p></div>
   {invoice?<><label>本行开票需求<select value={need} onChange={e=>select(e.target.value)}>{Object.entries(invoiceNeeds).map(([v,label])=><option key={v} value={v} disabled={!!r.distribution_hold&&['normal','special'].includes(v)}>{label}</option>)}</select></label>
    <small>{r.distribution_hold||'只登记需求。确认开票时仍需核对抬头并提交申请。'}</small></>:<>
    <label>下次跟进日期<input type="date" value={due} onChange={e=>date(e.target.value)}/></label>
    <div className="row"><Button onClick={()=>date(today)}>今天</Button><Button onClick={()=>date(nextDay(today))}>明天</Button></div>
    <label>跟进事项<input placeholder="例如，确认客户是否收到样品" maxLength={180} value={note} onChange={e=>setNote(e.target.value)}/></label>
    <small>到期后在个人工作台提醒。不会向客户发消息。</small></>}
   {error&&<p role="alert">{error}</p>}
   <div className="row"><Button disabled={busy} onClick={close}>取消</Button>
    {!invoice&&active(r)&&<Button disabled={busy||!note.trim()||!due} onClick={()=>save(true)}>标记完成</Button>}
    <Button kind="primary" disabled={busy||(invoice?need===r.need:!due||!note.trim())} onClick={()=>save(false)}>{invoice?'保存需求':'保存跟进'}</Button>
   </div>
  </div>
 </Modal>
}

export default function SalesFollow({session,go,openDesk,canArchive,back,home=false,memory}){
 const today=session.today
 const [edit,setEdit]=useState(null),[notice,say]=useState('')
 const [filters,update]=useState(memory.follow||{tab:home?'订单异常':'全部',q:'',client:'',offset:0})
 const {tab,q,client,offset}=filters
 function change(patch){memory.follow={...filters,offset:0,...patch};update(memory.follow);say('')}
 const [search,type]=useState(q)
 useEffect(()=>{
  if(search===q)return
  const id=setTimeout(()=>change({q:search}),260)
  return ()=>clearTimeout(id)
 },[search,filters])
 const query=new URLSearchParams({view:'sales_follow',tab,page:Math.floor(offset/pageSize)+1,size:pageSize,q:q.trim(),client})
 const {data,error,retry,stale}=useRead(endpoint+'?'+query,{auto:true,paused:!!edit||q!==search})
 const clients=useMemo(()=>[{value:'',label:'全部客户'},
  ...[...(data?.clients||[])].sort(new Intl.Collator('zh').compare).map(c=>({value:c,label:c})),
  {value:'?',label:'客户待确认'}],[data?.clients])
 const writable=session.desk_writes?.includes(endpoint)
 const check=hasModule(session,'crosscheck')
 const loading=!data||q!==search
 const counts=data?.counts||{}
 const rows=loading?[]:data.rows
 const pages=data?Math.ceil(data.total/data.size):0
 const pager=pages>1&&!loading&&<div className="row">
  <Button disabled={data.page===1} onClick={()=>change({offset:(data.page-2)*data.size})}>上一页</Button>
  <span>第 {data.page} / {pages} 页</span>
  <Button disabled={data.page===pages} onClick={()=>change({offset:data.page*data.size})}>下一页</Button>
 </div>
 if(error||stale)return <section className="panel">未能更新跟进清单 <Button onClick={retry}>重试</Button>
  <Button onClick={()=>{type('');change({client:'',q:'',tab:'全部'})}}>清除筛选</Button></section>
 const cards=[['订单异常',IconAdjustmentsHorizontal],['审批待处理',IconReceipt],['到期跟进',IconCalendarEvent],['发货在途',IconTruckDelivery]]
 const main=<div className="sf-body" aria-busy={loading}>
  {home&&<div className="sf-cards">{cards.map(([k,Icon])=><button key={k} aria-pressed={k===tab} onClick={()=>change({tab:k})}>
   <span><Icon size={17}/>{k}</span><strong>{loading?'—':counts[k]}</strong><small>行 <IconArrowRight size={15}/></small></button>)}</div>}
  <div className={home?'panel sf-list':'sf-list'}>
   <div className="between"><h2>{home?(tab==='订单异常'?'订单异常处理台':!data?'订单与待办':data.order_pool?'共享订单与个人待办':'我的订单与待办'):'客户订单'}</h2>{!loading&&<span className="sub">{data.orders} 单 · {data.total} 行</span>}{pager}</div>
   {home&&tab==='订单异常'&&<details className="sub sf-explain"><summary>异常判定说明</summary>从这里回到原单处理价差、缺报价和开票退回。未维护专属价的客户单独筛查，不算优先异常。审核状态来自吉客云，本页不自动审批或放行。</details>}
   <div className="sf-controls">
    <input type="search" placeholder="客户、双单号、商品或跟进事项" aria-label="搜索跟进" maxLength={180} value={search} onChange={e=>type(e.target.value)}/>
    <SmartSelect label="选择客户" value={client} options={clients} onChange={client=>change({client})}/>
    <select aria-label="跟进状态" disabled={!data} value={tab} onChange={e=>change({tab:e.target.value})}>{data?Object.keys(counts).map(k=><option key={k} value={k}>{k}（{counts[k]}）</option>):<option value={tab}>{tab}</option>}</select>
    {(client||search||tab!=='全部')&&<Button onClick={()=>{type('');change({client:'',q:'',tab:'全部'})}}>清除筛选</Button>}
   </div>
   {notice&&<p role="status" className="sf-notice">{notice}</p>}
   {loading?<p role="status">正在整理订单…</p>:!rows.length&&<p className="sub">当前没有符合条件的订单。</p>}
   {rows.map(r=><article key={r.line_id}>
    <div><strong>{r.goods_name} × {r.qty}</strong>
     <small>{r.client||'客户待确认'} · {r.sku} {r.spec}</small>
     <button className="sf-link" onClick={()=>openDesk('sales-desk',{order:r,initial:'sale'})}>{r.order_no}</button>
     {r.web_order_no&&<small>网店 {r.web_order_no}</small>}
    </div>
    <div><b>{r.status_name||'状态待确认'}</b><small>{r.ordered_at.slice(0,10)}</small>
     {exceptionLabels(r,check).length>0&&<div className="sf-issues">{exceptionLabels(r,check).map(label=><span key={label}>{label}</span>)}</div>}
     {check&&!r.void&&(r.variance||missingQuote(r)||unsureQuote(r)||unmaintainedQuote(r))&&<button className="sf-link sf-amber" onClick={()=>go({page:'crosscheck',q:r.order_no,lineId:r.line_id})}>填写校对意见 →</button>}
     {review(r)&&<button className="sf-link" onClick={()=>openDesk('sales-desk',{order:r,initial:'sale'})}>查看待审原单 →</button>}
    </div>
    <div>{!r.void&&!r.gift?<><b>{invoiceNeeds[r.need]}</b><small>{invoiceStages[stage(r)]?.[0]||'待核对'}</small>
     {writable&&r.editable&&<button className="sf-link" onClick={()=>setEdit({item:r,invoice:true})}>修改需求</button>}
     {r.invoice_hold&&<small className="sf-amber">{r.invoice_hold}</small>}
     {(r.invoice_hold||['returned','none'].includes(stage(r)))&&<button className="sf-link" onClick={()=>openDesk('sales-desk',{order:r,initial:'invoice'})}>{r.invoice_hold?'查看原因':'开票申请'}</button>}</>:<small>{r.gift?'赠品':'已取消'}</small>}</div>
    <div>{r.task&&<><b className={active(r)&&r.task.due<=today?'sf-amber':''}>{r.task.done?'已跟进':r.task.due+' 跟进'}</b><small>{r.task.note}</small></>}
     {writable&&<Button kind="soft" onClick={()=>setEdit({item:r})}>{active(r)?'更新跟进':'安排跟进'}</Button>}
     {canArchive&&<button className="sf-link" onClick={()=>go({page:'archive',initial:{order:r.order_no}})}>资料</button>}</div>
   </article>)}
   {pager}
  </div>
  {edit&&<Edit {...edit} today={today} version={data.version} close={()=>setEdit(null)} saved={m=>{setEdit(null);say(m);retry()}}/>}
 </div>
 const info=!data?'正在读取订单…':(data.order_pool?'共享订单池 ':'本人负责 ')+data.all_orders+' 单'+(data.order_pool?' · 业绩和应收只计本人订单':'')+' · 吉客云快照 '+data.observed.slice(0,16).replace('T',' ')
 return home?<section className="stack"><div className="between"><div><h1>我的销售工作台</h1><small className="sub">{info}</small></div>
  <div className="row">{hasModule(session,'repurchase')&&<Button kind="primary" onClick={()=>go({page:'repurchase'})}>查看复购提醒</Button>}
  {session.desk_access?.includes('/api/collection-desk')&&<Button onClick={()=>openDesk('collection-desk',{initial:'open'})}>跟进应收款</Button>}</div></div>{main}</section>:
  <Drawer title="客户跟进" subtitle={info} onClose={back}>{main}</Drawer>
}
