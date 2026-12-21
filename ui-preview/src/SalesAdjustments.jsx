import React,{useState} from 'react'
import {Button, Tag, money} from './ui.jsx'

const status={pending:'待财务核准',approved:'已核准',rejected:'已驳回'}

function Evidence({entry}) {
 const t=entry.ticket
 return <>
   <div className="between">
     <strong>调整 #{entry.id} · {t.kind} · {money(t.refund)}</strong>
     <Tag>{status[entry.state]}</Tag>
   </div>
   <p>{entry.maker} 于 {entry.day} 提交 · 售后日 {t.day} · {t.qty} 件 · 凭据 {t.reference}</p>
   <p>{t.note}{t.tracking&&' · '+t.carrier+' '+t.tracking}{t.replacement&&' · 换出 '+t.replacement}</p>
   <p>{entry.state==='approved'?'核准':'拟调整'}净额 {money(entry.net_before)} → {money(entry.net_after)}</p>
   {entry.decided&&<small>{entry.decided} · {entry.checker}{entry.evidence&&' · '+entry.evidence}</small>}
 </>
}

export function AdjustmentList({data,choose,changeBatch}){
 return <section className="sd-section">
   <div className="between"><h3>跨期调整 · {data.matched} 笔</h3><Tag>待核准 {data.waiting} 笔</Tag></div>
   <p>已核准 {data.approved} 笔 · 销售净额调减 <strong>{money(data.reduction)}</strong></p>
   <small>按核准或驳回日期统计，待核准按提交日列示。调减额不代表已退回款项。</small>
   {!data.rows.length&&<p>当前范围内没有调整单。需要处理历史订单时，请从销售对账单找到已关账订单，点击「跨期售后」。</p>}
   {data.rows.map(entry=><div key={entry.id} className="sd-hint">
     <strong>{entry.client} · {entry.source.order_no} · {entry.sku}</strong>
     <p>{entry.source.goods_name} · 下单于 {entry.source.ordered_at.slice(0,10)}</p>
     <Evidence entry={entry}/>
     {entry.follow_up&&<p className="sd-error">本行当前进度 · {entry.follow_up}</p>}
     <div><Button kind="soft" onClick={()=>choose(entry.source,'after')}>{entry.can_decide?'复核调整':'查看订单与凭证'}</Button></div>
   </div>)}
   {data.matched>data.batch_size&&<div className="row">
     <Button disabled={!data.segment} onClick={()=>changeBatch(data.segment-1)}>上一批</Button>
     <strong>第 {data.segment+1} / {Math.ceil(data.matched/data.batch_size)} 批</strong>
     <Button disabled={(data.segment+1)*data.batch_size>=data.matched} onClick={()=>changeBatch(data.segment+1)}>下一批</Button>
   </div>}
 </section>
}

export function AdjustmentHistory({data,save,edit}){
 const [evidence,set]=useState('')
 const [confirmed,check]=useState(false)
 const submit=(entry,decision)=>save('adjustment_decide',()=>({request_id:entry.id,decision,evidence,confirmed}))
 return (data.adjustments||[]).map(entry=><div key={entry.id} className="sd-hint">
   <Evidence entry={entry}/>
   {entry.state==='pending'&&(entry.can_decide&&edit?<div className="sd-grid">
     <label className="sd-wide">财务复核凭据或驳回原因<input maxLength={180} required value={evidence} onChange={e=>{set(e.target.value);check(false)}}/></label>
     <label className="sd-wide sd-ar-check"><input type="checkbox" checked={confirmed} onChange={e=>check(e.target.checked)}/>已核对原单、售后凭据与调整差额</label>
     <div className="row sd-wide">
       <Button disabled={!confirmed||!evidence.trim()} onClick={()=>submit(entry,'rejected')}>驳回申请</Button>
       <Button kind="primary" disabled={!confirmed||!evidence.trim()||!!data.line.hold} onClick={()=>submit(entry,'approved')}>核准当期调整</Button>
     </div>
   </div>:<p>等待另一位财务或管理员核准。核准前暂停催收，销售净额保持不变。</p>)}
 </div>)
}
