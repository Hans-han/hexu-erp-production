import React,{useState} from 'react'
import {IconCalendarEvent,IconReceipt,IconTruckDelivery,IconAdjustmentsHorizontal,IconArrowRight} from '@tabler/icons-react'
import {useRead,post} from './liveApi.js'
import {Button,Drawer,Modal} from './ui.jsx'
import {invoiceStages,invoiceNeeds} from './SalesInvoiceStatus.jsx'
import {hasModule} from './moduleAccess.js'
import './salesFollow.css'

const endpoint='/api/sales-desk'
const unique=rows=>new Set(rows.map(x=>x.order_no)).size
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
   {invoice?<><label>本行开票需求<select value={need} onChange={e=>select(e.target.value)}>{Object.entries(invoiceNeeds).map(([v,label])=><option key={v} value={v}>{label}</option>)}</select></label>
    <small>只登记需求。确认开票时仍需核对抬头并提交申请。</small></>:<>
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
 const {data,error,retry,stale}=useRead(endpoint+'?view=sales_follow',{auto:true,paused:!!edit})
 if(error||stale)return <section className="panel">未能更新跟进清单 <Button onClick={retry}>重试</Button></section>
 if(!data)return <p role="status">正在整理本人订单…</p>
 const writable=session.desk_writes?.includes(endpoint)
 const check=hasModule(session,'crosscheck')
 const all=data.rows
 const clients=[...new Set(all.map(x=>x.client).filter(Boolean))].sort((a,b)=>a.localeCompare(b,'zh'))
 const base=all.filter(r=>(!client||(client==='?'?!r.client:r.client===client))&&
   [r.client,r.order_no,r.web_order_no,r.goods_name,r.sku,r.spec,r.source_brand,r.task?.note].some(s=>s?.toLowerCase().includes(q.trim().toLowerCase())))
 const rules={
  '全部':()=>true,'订单异常':r=>exceptionLabels(r,check).length>0,'审批待处理':review,'到期跟进':r=>active(r)&&r.task.due<=today,'跟进中':active,'已跟进':r=>r.task?.done,
  '待审核':r=>r.status==='1010','审核中':r=>r.status==='1020','待发货':r=>['4110','4111','4112','4113','4130'].includes(r.status),
  '发货在途':r=>r.status==='6000','已完成':r=>r.status==='9090','已取消':r=>r.void,
  '待确认票种':r=>!r.void&&!r.gift&&r.need==='pending'&&['none','unpriced'].includes(stage(r)),
  '已退回':r=>!r.void&&stage(r)==='returned','开票中':r=>!r.void&&['ready','pending','handoff'].includes(stage(r)),
  '已开票':r=>stage(r)==='issued',...(check?{'价格差异':r=>!r.void&&r.variance,'缺报价':r=>!r.void&&missingQuote(r),'客户无报价':r=>!r.void&&unmaintainedQuote(r),'报价待核':r=>!r.void&&unsureQuote(r)}:{})
 }
 const cards=[['订单异常',IconAdjustmentsHorizontal],['审批待处理',IconReceipt],['到期跟进',IconCalendarEvent],['发货在途',IconTruckDelivery]]
 const selectedRule=rules[tab]||rules['全部']
 const counts=Object.fromEntries(Object.entries(rules).map(([name,rule])=>[name,base.filter(rule).length]))
 const rows=base.filter(selectedRule).sort((a,b)=>(active(a)?a.task.due:'9999').localeCompare(active(b)?b.task.due:'9999'))
 const start=offset>=rows.length?0:offset
 const main=<div className="sf-body">
  {home&&<div className="sf-cards">{cards.map(([k,Icon])=><button key={k} aria-pressed={k===tab} onClick={()=>change({tab:k})}>
   <span><Icon size={17}/>{k}</span><strong>{counts[k]}</strong><small>行 <IconArrowRight size={15}/></small></button>)}</div>}
  <div className={home?'panel sf-list':'sf-list'}>
   <div className="between"><h2>{home?(tab==='订单异常'?'订单异常处理台':'我的订单与待办'):'客户订单'}</h2><span className="sub">{unique(rows)} 单 · {rows.length} 行</span></div>
   {home&&tab==='订单异常'&&<details className="sub sf-explain"><summary>异常判定说明</summary>从这里回到原单处理价差、缺报价和开票退回。未维护专属价的客户单独筛查，不算优先异常。审核状态来自吉客云，本页不自动审批或放行。</details>}
   <div className="sf-controls">
    <input type="search" placeholder="客户、双单号、商品或跟进事项" aria-label="搜索跟进" value={q} onChange={e=>change({q:e.target.value})}/>
    <select aria-label="选择客户" value={client} onChange={e=>change({client:e.target.value})}><option value="">全部客户</option>{clients.map(c=><option key={c}>{c}</option>)}<option value="?">客户待确认</option></select>
    <select aria-label="跟进状态" value={tab} onChange={e=>change({tab:e.target.value})}>{Object.keys(rules).map(k=><option key={k} value={k}>{k}（{counts[k]}）</option>)}</select>
    {(client||q||tab!=='全部')&&<Button onClick={()=>change({client:'',q:'',tab:'全部'})}>清除筛选</Button>}
   </div>
   {notice&&<p role="status" className="sf-notice">{notice}</p>}
   {!rows.length&&<p className="sub">当前没有符合条件的订单。</p>}
   {rows.slice(start,start+15).map(r=><article key={r.line_id}>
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
     {['returned','none'].includes(stage(r))&&<button className="sf-link" onClick={()=>openDesk('sales-desk',{order:r,initial:'invoice'})}>开票申请</button>}</>:<small>{r.gift?'赠品':'已取消'}</small>}</div>
    <div>{r.task&&<><b className={rules['到期跟进'](r)?'sf-amber':''}>{r.task.done?'已跟进':r.task.due+' 跟进'}</b><small>{r.task.note}</small></>}
     {writable&&<Button kind="soft" onClick={()=>setEdit({item:r})}>{active(r)?'更新跟进':'安排跟进'}</Button>}
     {canArchive&&<button className="sf-link" onClick={()=>go({page:'archive',initial:{order:r.order_no}})}>资料</button>}</div>
   </article>)}
   {rows.length>15&&<div className="row"><Button disabled={!start} onClick={()=>change({offset:start-15})}>上一页</Button>{start/15+1} / {Math.ceil(rows.length/15)}<Button disabled={start+15>=rows.length} onClick={()=>change({offset:start+15})}>下一页</Button></div>}
  </div>
  {edit&&<Edit {...edit} today={today} version={data.version} close={()=>setEdit(null)} saved={m=>{setEdit(null);say(m);retry()}}/>}
 </div>
 const info='本人负责 '+unique(all)+' 单 · 吉客云快照 '+data.observed.slice(0,16).replace('T',' ')
 return home?<section className="stack"><div className="between"><div><h1>我的销售工作台</h1><small className="sub">{info}</small></div>
  <div className="row">{hasModule(session,'repurchase')&&<Button kind="primary" onClick={()=>go({page:'repurchase'})}>查看复购提醒</Button>}
  {session.desk_access?.includes('/api/collection-desk')&&<Button onClick={()=>openDesk('collection-desk',{initial:'open'})}>跟进应收款</Button>}</div></div>{main}</section>:
  <Drawer title="客户跟进" subtitle={info} onClose={back}>{main}</Drawer>
}
