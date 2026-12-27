import React,{useState} from 'react'
import {Button,money} from './ui.jsx'

const title={
 invoice_handoff:'登记财务交接',
 invoice_withdraw:'撤回未开申请',
 invoice_review:'复核原票',
 invoice_correct:'登记红字更正'
}
const attest={
 invoice_handoff:'已将开票申请交给财务，尚未取得实票',
 invoice_withdraw:'已核实未开票，已交接的申请也已撤回',
 invoice_review:'已对照凭据，原票品名、数量和金额仍与售后台账一致',
 invoice_correct:'已收到红字实票，确认原票号和本行冲减金额、件数'
}

function Timeline({request}){
 const {issued,credits=[],reviews=[],handoff,withdrawn}=request
 return <>
   {handoff&&<p>交接流水 {handoff.reference} · {handoff.actor} · {handoff.day} · {handoff.evidence}</p>}
   {withdrawn&&<p>已撤回 · {withdrawn.actor} · {withdrawn.day} · {withdrawn.evidence}</p>}
   {reviews.map((r,i)=><p key={i}>原票复核 · {r.actor} · {r.day} · {r.evidence}</p>)}
   {credits.map(c=><p key={c.credit_no}>红字票 {c.credit_no} · 原票 {issued.out_no} · 冲减 {money(c.amount)} / {c.qty} 件 · {c.actor} · {c.day} · {c.evidence}</p>)}
 </>
}

export default function InvoiceEvents({line,totals,canAct,save,value,platformHold}){
 const [p,set]=useState({action:'',out_no:'',credit_no:'',reference:'',amount:'',qty:'',confirmed:false,evidence:''})
 const invoice=line.invoice,issued=invoice?.issued,balance=invoice?.effective,history=line.invoice_history||[]
 const options=[]
 const diff=balance&&balance.amount>totals.net&&totals.net>0&&balance.qty>=line.invoice_qty
 const unchanged=balance&&balance.amount===totals.net&&balance.qty===line.invoice_qty
 if(canAct&&invoice&&!invoice.reversed){
   if(!platformHold&&invoice.review&&(!issued||unchanged))options.push('invoice_review')
   if(issued)options.push('invoice_correct')
   else{
     if(!platformHold&&!invoice.review&&!invoice.handoff)options.push('invoice_handoff')
     options.push('invoice_withdraw')
   }
 }
 const change=patch=>set({...p,confirmed:false,...patch})
 const choose=action=>set({action:p.action===action?'':action,mode:diff?'difference':'full',
   out_no:'',credit_no:'',reference:'',amount:'',qty:'',confirmed:false,evidence:''})
 const correction=p.action==='invoice_correct',handoff=p.action==='invoice_handoff'
 const amount=balance&&(p.mode==='difference'?balance.amount-totals.net:balance.amount)
 const qty=balance&&(p.mode==='difference'?balance.qty-line.invoice_qty:balance.qty)
 let cents=null
 try{cents=value(p.amount,true)}catch{}
 const equal=correction&&p.out_no.trim().toUpperCase()===issued.out_no.toUpperCase()&&p.credit_no.trim()
    &&p.credit_no.trim().toUpperCase()!==p.out_no.trim().toUpperCase()&&cents===amount&&/^\d+$/.test(p.qty)&&+p.qty===qty
 const valid=p.evidence.trim()&&(!correction||equal)&&(!handoff||p.reference.trim())
 const field=(key,label,mode='text',maxLength=64)=><label>{label}
  <input required autoComplete="off" inputMode={mode} maxLength={maxLength} value={p[key]} onChange={e=>change({[key]:e.target.value})}/>
 </label>
 const submit=()=>{
   if(!valid||!p.confirmed)return
   save(p.action,()=>({evidence:p.evidence.trim(),confirmed:true,...(correction?
      {mode:p.mode,out_no:p.out_no.trim(),credit_no:p.credit_no.trim(),amount:cents,qty:+p.qty}:
      handoff?{reference:p.reference.trim()}:{})}))
 }
 return <>
  {history.length>0&&<details>
    <summary>历次申请与原票 · {history.length} 条</summary>
    {history.map((item,i)=><div className="sd-hint" key={i}>
       <strong>{item.day} · {item.kind} · {item.title.title} · {item.name}</strong>
       <p>进项 {item.in_no} · {money(item.in_amount)} · {item.in_qty} 件</p>
       <p>{item.issued?'原销项 '+item.issued.out_no:'原申请'} · {money(item.amount)} · {item.out_qty} 件</p>
       <Timeline request={item}/>
    </div>)}
  </details>}
  {invoice&&<Timeline request={invoice}/>}
  {invoice?.credits?.length>0&&<strong>冲减后销项净额 {money(balance.amount)} · {balance.qty} 件</strong>}
  {options.length>0&&<div>
   <div className="row">{options.map(key=><Button kind="soft" key={key} onClick={()=>choose(key)}>{p.action===key?'收起':title[key]}</Button>)}</div>
   {options.includes(p.action)&&<div className="sd-hint">
    <strong>{title[p.action]}</strong>
    <p className="sub">仅登记实际凭据，ERP 不向税务平台提交开票、撤回或红冲指令。</p>
    {correction&&<>
      <label>更正方式<select value={p.mode} onChange={e=>change({mode:e.target.value,qty:'',amount:''})}>
        {diff&&<option value="difference">按售后差额冲减</option>}
        <option value="full">冲销本行剩余票额{totals.net>0?'并重开':''}</option>
      </select></label>
      <p>本行应冲减 {money(amount)} · {qty} 件，金额填正数。仅调金额时件数填 0。</p>
      <div className="sd-grid">
       {field('out_no','原销项票号')}{field('credit_no','红字票号')}
       {field('amount','本行冲减金额（元）','decimal',15)}{field('qty','本行冲减件数','numeric',9)}
      </div>
      {!equal&&p.amount&&p.qty&&<p className="sd-error">请核对票号、金额和件数。</p>}
    </>}
    {handoff&&field('reference','本行交接流水号')}
    {field('evidence','凭据编号或复核依据','text',180)}
    <label className="ic-confirm"><input type="checkbox" checked={p.confirmed} disabled={!valid} onChange={e=>change({confirmed:e.target.checked})}/>{attest[p.action]}</label>
    <Button kind="primary" disabled={!valid||!p.confirmed} onClick={submit}>确认{title[p.action]}</Button>
   </div>}
  </div>}
 </>
}
