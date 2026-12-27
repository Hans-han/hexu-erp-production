import {receiptSamples} from './receiptSamples.js'
import React,{useState} from 'react'
import {useRead} from './liveApi.js'
import {useLocalBook} from './localBook.js'
import {personalRecord,today} from './localOrderFlow.js'
import {Button,Tag,number,money} from './ui.jsx'

const kinds={all:'全部明细',conflicts:'信息冲突',ambiguous:'多重候选',unmatched:'未匹配',matched:'已关联'}
const transitLabels={difference:'有价差',conflict:'资料冲突'}
const size=10

export default function ReceiptReview({period,go,tasks,stale,memory,transit=false}){
 const filterKey=transit?'transitFilter':'receiptFilter'
 const prior=memory[filterKey]
 const taskID=row=>(transit?'quote-review-':'receipt-review-')+row.line_id
 const labels=transit?transitLabels:kinds
 const samples=receiptSamples&&!transit&&period.observations?.state==='ready'
 const verified=period.delivery_checks?.corroborated_lines
 const options={...kinds,...(verified>0?{corroborated:'结算金额相符'}:{}),...(samples?{observed:'已抽查单价'}:{})}
 const counts={...period.pending_receipts,corroborated:verified,...(receiptSamples&&samples?{observed:period.observations.matched}:{})}
 // A previously selected filter must not survive when this build or snapshot lacks it.
 const [stored,change]=useState(()=>prior?.through===period.coverage_end?prior.query:{kind:'all',offset:0,q:''})
 const query=Object.hasOwn(options,stored.kind)?stored:{kind:'all',offset:0,q:stored.q}
 const [draft,type]=useState(query.q)
 const [notice,say]=useState(''),[warning,warn]=useState('')
 const req=useRead(transit?'/api/local-transit-exceptions?offset='+query.offset:'/api/local-receipt-review?'+new URLSearchParams(query))
 const book=useLocalBook(tasks?'operations':'')
 const data=req.data
 const {offset,kind}=query
 const ok=data?.state==='ready'&&data.coverage_end===period.coverage_end&&data.start===period.start&&data.end===period.end&&
    data.offset===offset&&Array.isArray(data.rows)&&Number.isSafeInteger(data.total)&&data.total>=0&&
    (kind!=='corroborated'||(query.q?data.total<=verified:data.total===verified)&&
       data.rows.every(r=>r.kind==='matched'&&!r.movement))&&
    (!transit||data.total===period.differences+period.conflicts&&data.rows.length===Math.min(size,data.total-offset)&&
    data.rows.every(row=>row.kind==='conflict'||row.kind==='difference'&&Number.isSafeInteger(row.offer)&&Number.isSafeInteger(row.sale)))
 const ids=new Set(book.rows.map(r=>r.id))
 function search(next){
   const updated={...query,...next}
   memory[filterKey]={through:period.coverage_end,query:updated}
   say('');warn('');change(updated)
 }
 async function assign(row){
   if(!ok||stale||req.stale||!tasks||book.loading||book.error||book.saving||ids.has(taskID(row)))return
   say('');warn('')
   const matched=row.kind==='matched'
   const item=personalRecord('运营待办',row,{id:taskID(row),day:today(),priority:matched?'常规':'优先',
     title:transit?'核对在途报价 · '+labels[row.kind]:matched?'核对供货价和进项凭证':'核对采购入库 · '+kinds[row.kind],action:'核对订单',
     note:[row.sku,row.spec,row.reason].filter(Boolean).join(' · ').slice(0,180)})
   try{
     await book.save([item,...book.rows])
     say('已加入本机运营待办。核价与开票进度未变。')
   }catch(error){warn(error.message||'保存失败，请重新打开核对。')}
 }
 return <section className="hx-map-receipts" aria-label={transit?'在途报价差异':'逐单查采购入库'}>
  {transit?<><h3>在途报价差异</h3>
   <p>按原单和有效报价比对单价。资料冲突时先核实商品和订单，不自动改价。
    {tasks&&<Button kind="link" disabled={book.saving} onClick={()=>go({page:'suite',view:'ops-tasks'})}>我的运营待办</Button>}
   </p></>:<>
  <h3>采购入库核对</h3>
  <p>按双单号和商品行核对。入库关联不确认供货价，补证待办仅自己可见。</p>
  {kind==='corroborated'&&<p className="lop-explain">按整单核对供应商结算金额与入库剩余金额，金额相符仍须核实采购单价和进项票。</p>}
  {receiptSamples&&samples&&kind==='observed'&&<p className="lop-explain"><strong>仅开发验收</strong>
    {period.observations.api_checked_at&&<> · {period.observations.api_checked_at.slice(0,16)} 已用吉客云 API 复核 {number(period.observations.sample)} 行入库价，均未成本核算、未结算。</>}
    入库价不能代替已核算供货价，不计入送审。</p>}
  <form className="row" onSubmit={e=>{e.preventDefault();search({q:draft.trim(),offset:0})}}>
    <select aria-label="采购关联状态" value={kind} onChange={e=>search({kind:e.target.value,offset:0,q:draft.trim()})}>
     {Object.entries(options).map(([k,v])=><option key={k} value={k}>{v} · {number(k==='all'?period.lines:counts[k])}</option>)}
    </select>
    <input type="search" value={draft} aria-label="查采购关联" placeholder="双单号、商品或 SKU" maxLength={80} onChange={e=>type(e.target.value)}/>
    <Button type="submit">查找</Button>
    {tasks&&<Button kind="link" disabled={book.saving} onClick={()=>go({page:'suite',view:'ops-tasks'})}>我的运营待办</Button>}
  </form></>}
  {stale&&<p role="status">资料已过期，仅供核对。</p>}
  {book.error&&<p role="alert">个人待办读取失败，暂时无法新增。</p>}
  {notice&&<p role="status">{notice}</p>}
  {warning&&<p role="alert">{warning}</p>}
  {req.error||data&&!ok?<p role="alert">本机资料未核齐。<Button kind="link" onClick={req.retry}>重新核对</Button></p>:
    !ok?<p role="status">正在逐行核对…</p>:<>
    <div aria-live="polite">共 {number(data.total)} 行{data.total?' · 第 '+number(offset+1)+'–'+number(offset+data.rows.length)+' 行':'，请调整筛选条件'}</div>
    {data.rows.map(row=><article key={row.line_id}>
      <div><strong>{row.goods_name}</strong><p>{[row.sku,row.spec,'数量 '+number(row.qty)].filter(Boolean).join(' · ')}</p>
       {samples&&row.movement&&<p><strong>{row.movement.platform} · 含税 {money(row.movement.taxed)} / {row.movement.unit}</strong><br/>
         {row.movement.source} · 入库成本单价 {money(row.movement.cost)} · 成本来源「{row.movement.status}」</p>}
       <small>吉客云 {row.order_no} · 网店 {row.web_order_no}</small></div>
      <div><Tag tone={row.kind==='matched'?'green':'amber'}>{labels[row.kind]}</Tag>
        {transit&&row.kind==='difference'&&<p><strong>原单 {money(row.sale)} · 报价 {money(row.offer)}</strong><br/>每件差额 {money(row.sale-row.offer)}</p>}
        <p>{samples&&row.movement?
          '单价仅供核对，仍缺核定凭证。'+(row.reason.includes('请补采购价凭证')?row.reason:''):row.reason}</p></div>
      <div className="row">
       <Button kind="link" disabled={book.saving} onClick={()=>go({page:'desk',work:{name:'sales-desk',initial:'price',order:{
         line_id:row.line_id,order_no:row.order_no,web_order_no:row.web_order_no,sku:row.sku,
         qty:row.qty,spec:row.spec,receiptReview:transit?
          {transit:true,reason:row.reason,price:row.kind==='difference'?{sale:row.sale,offer:row.offer}:null}:
          samples&&row.movement?
          {reason:row.reason,movement:row.movement,at:period.observations.observed_at}:{reason:row.reason}}}})}>核价详情</Button>
       {tasks&&(!transit||row.source_ref&&row.key)&&<Button disabled={!!(ids.has(taskID(row))||book.loading||book.error||book.saving||stale||req.stale)} onClick={()=>assign(row)}>
         {ids.has(taskID(row))?'已建待办':transit?'加入核对待办':'加入补证待办'}</Button>}
      </div>
    </article>)}
    {data.total>size&&<div className="row">
     <Button disabled={!offset} onClick={()=>search({offset:offset-size})}>上一页</Button>
     <span>第 {offset/size+1} / {Math.ceil(data.total/size)} 页</span>
     <Button disabled={offset+size>=data.total} onClick={()=>search({offset:offset+size})}>下一页</Button>
    </div>}
  </>}
 </section>
}
