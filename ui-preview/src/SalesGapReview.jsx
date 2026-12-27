import React,{useState} from 'react'
import {Button,number} from './ui.jsx'
import {useRead} from './liveApi.js'
import {Book} from './CustomerPriceBook.jsx'

const size=10
const labels={customer_missing:'缺客户编号',no_offer:'缺客户报价',zero_amount:'非赠品零价'}

export default function SalesGapReview({period,go,memory,stale}){
 const prior=memory.salesGaps
 const options=Object.keys(labels).filter(k=>Number.isSafeInteger(period[k])&&period[k]>0&&
   (k==='zero_amount'||['web','api'].includes(period.quote_source)))
 const [view,change]=useState(()=>prior?.through===period.coverage_end&&options.includes(prior.kind)?
   prior:{kind:options[0],q:'',offset:0})
 const {q,offset,kind}=view
 const [draft,type]=useState(q)
 const [sku,openBook]=useState('')
 const req=useRead('/api/local-receipt-review?'+new URLSearchParams({kind,q,offset}))
 const d=req.data
 const valid=d?.state==='ready'&&d.coverage_end===period.coverage_end&&d.start===period.start&&d.end===period.end&&
   d.offset===offset&&Number.isSafeInteger(d.total)&&d.total>=offset&&
   (q?d.total<=period[kind]:d.total===period[kind])&&Array.isArray(d.rows)&&
   d.rows.length===Math.min(size,d.total-offset)&&d.rows.every(r=>r.kind===kind&&r.line_id)
 function set(next){
   const v={...view,...next,through:period.coverage_end}
   memory.salesGaps=v
   type(v.q);change(v)
 }
 function detail(r){
   memory.salesGaps={...view,through:period.coverage_end}
   go({page:'desk',work:{name:'sales-desk',initial:'price',order:{
    line_id:r.line_id,order_no:r.order_no,web_order_no:r.web_order_no,sku:r.sku,qty:r.qty,spec:r.spec
   }}})
 }
 return <section className="hx-map-receipts" aria-label="客户与报价缺项">
   <div className="between"><h3>客户与报价缺项</h3>
    {kind==='customer_missing'&&<Button kind="link" onClick={()=>go({page:'distribution'})}>分销客户关系</Button>}
   </div>
   <p>按吉客云原单和报价核对。补录本地协议后，原单缺项仍保留。零价行可能同时缺客户或报价。</p>
   <form className="row" onSubmit={e=>{e.preventDefault();set({q:draft.trim(),offset:0})}}>
     <select aria-label="销售缺项类型" value={kind} onChange={e=>set({kind:e.target.value,q:'',offset:0})}>
       {options.map(k=><option key={k} value={k}>{labels[k]} · {number(period[k])} 行</option>)}
     </select>
     <input type="search" value={draft} onChange={e=>type(e.target.value)} aria-label="查找缺项订单" placeholder="订单编号、网店单号、商品或 SKU" maxLength={80}/>
     <Button type="submit">查找</Button>
     {q&&<Button type="button" kind="link" onClick={()=>set({q:'',offset:0})}>清除</Button>}
   </form>
   {(stale||req.stale)&&<p role="status">历史快照仅供排查，更新来源后再送审。</p>}
   {req.error||d&&!valid?<p role="alert">来源已变化或资料未核齐，请重新打开核对。</p>:!valid?
    <p role="status">正在逐行核对…</p>:<>
     <div aria-live="polite">{d.total?'共 '+number(d.total)+' 行 · 第 '+number(offset+1)+'–'+number(offset+d.rows.length)+' 行':'没有匹配的明细'}</div>
     {d.rows.map(r=><article key={r.line_id}>
       <div><strong>{r.goods_name}</strong>
        <p>{[r.sku,r.spec,'数量 '+number(r.qty)].filter(Boolean).join(' · ')}</p>
        <small>吉客云 {r.order_no} · 网店 {r.web_order_no}</small></div>
       <div>{r.reason}</div>
       <div className="row">
        {kind==='no_offer'&&r.sku&&<Button kind="link" onClick={()=>openBook(r.sku)}>查价格档案</Button>}
        <Button onClick={()=>detail(r)}>核价详情</Button>
       </div>
     </article>)}
     {d.total>size&&<div className="row">
       <Button disabled={!offset} onClick={()=>set({offset:offset-size})}>上一页</Button>
       <span>第 {offset/size+1} / {Math.ceil(d.total/size)} 页</span>
       <Button disabled={offset+size>=d.total} onClick={()=>set({offset:offset+size})}>下一页</Button>
     </div>}
    </>}
   {sku&&<Book from={period.start} to={period.end} initialQuery={sku} close={()=>openBook('')}/>}
 </section>
}
