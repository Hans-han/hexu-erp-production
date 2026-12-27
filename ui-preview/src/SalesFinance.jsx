import React,{useState} from 'react'
import {Button,Tag,money} from './ui.jsx'

function TotalCheck({group,save,edit,value}){
 const [raw,set]=useState('')
 let amount=null
 try{amount=value(raw,true)}catch{}
 const diff=amount==null||group.amount==null?null:amount-group.amount
 return <div className="sd-total-row">
  <div><b>{group.side==='in'?'上游进项':group.side==='credit'?'红字冲减（正额）':'下游销项'} · {group.number}</b>
   <p>{group.count} 行合计 <strong>{money(group.amount)}</strong></p>
   <details><summary>关联订单（{group.orders.length}）</summary>{group.orders.join('、')}</details></div>
  {group.issue?<span className="sd-error">{group.issue}</span>:group.verified?<Tag>整票金额一致 · {group.actor}</Tag>:
   edit?<div>
    {group.changed&&<p className="sd-error">关联行有变，请重新核对</p>}
    <label>票面总额（元）<input value={raw} inputMode="decimal" placeholder="按发票填写" maxLength={16} onChange={e=>set(e.target.value)}/></label>
    {raw&&<p role="status" className={diff===0?'sub':'sd-warn'}>{diff===null?'金额最多两位小数':diff===0?'金额相符':(diff>0?'票面多 ':'票面少 ')+money(Math.abs(diff))}</p>}
    <Button kind="soft" disabled={diff!==0} onClick={()=>save('invoice_total',()=>({number:group.number,side:group.side,
      fingerprint:group.fingerprint,amount,confirmed:true}))}>确认整票金额</Button>
   </div>:<span>尚未核对</span>}
 </div>
}

export function InvoiceTotals({groups,save,edit,value}){
 if(!groups?.length)return null
 const pending=groups.filter(g=>!g.verified)
 return <details className="sd-section sd-group-check">
   <summary>整票核对 · 已核 {groups.length-pending.length} / {groups.length} 张</summary>
   <p className="sub">进项、原销项与红字票分别核对整张票面金额，红字金额填正数。总额包含本次查询范围外的关联行。请先确认所有商品行均已登记，再核对票面总额。</p>
   {groups.map(g=><TotalCheck key={g.side+g.number+g.fingerprint} group={g} {...{save,edit,value}}/>)}
 </details>
}

function ReturnProof({data,today,save,value}){
 const {cash_receipts=[],adjustment,received}=data
 const [draft,set]=useState({original:'',ref:'',paid_on:today,amount:'',evidence:'',confirmed:false})
 const choices=cash_receipts.filter(p=>p.available>0)
 const payment=choices.find(p=>p.ref===draft.original)
 const limit=Math.min(adjustment.excess,payment?.available||0)
 const input=k=>({value:draft[k],required:true,onChange:e=>set({...draft,[k]:e.target.value,confirmed:false})})
 const submit=e=>{
  e.preventDefault()
  save('receipt_return',()=>{
   const amount=value(draft.amount)
   if(!payment||!draft.confirmed||!amount||amount>limit)throw Error('请确认原收款和退回金额，不能超过本笔可退上限。')
   return {...draft,received,amount}
  })
 }

 return <div className="sd-hint">
   <h3>凭证退回</h3>
   <p>仅登记实际已原路退回的款项，系统不会转账。分次退回时每笔使用独立银行流水。超收处理完毕后，请再次核定应收。</p>
   <form className="sd-grid" onSubmit={submit}>
    <label className="sd-wide">原收款流水
     <select {...input('original')}><option value="">请选择本单已核销的流水</option>
      {choices.map(p=><option key={p.ref} value={p.ref}>{p.ref} · {p.paid_on} · {p.payer} · 尚可退回 {money(p.available)}</option>)}
     </select>
    </label>
    {payment&&<p className="sd-wide">{payment.payee} → {payment.payer} · 本笔最多退回 {money(limit)}</p>}
    <label>退回流水号<input {...input('ref')} maxLength={80}/></label>
    <label>退回日期<input {...input('paid_on')} type="date" min={payment?.paid_on} max={today}/></label>
    <label>实际退回金额（元）<input {...input('amount')} inputMode="decimal" maxLength={15}/></label>
    <label>退回凭证编号或存档位置<input {...input('evidence')} maxLength={180}/></label>
    <label className="sd-wide sd-ar-check"><input type="checkbox" required checked={draft.confirmed}
       onChange={e=>set({...draft,confirmed:e.target.checked})}/>已核对原收款、付款主体、金额和到账凭证，款项已按原路退回</label>
    <Button kind="primary" type="submit" disabled={!draft.confirmed||!payment}>{data.dual?'提交凭证退回审批':'登记凭证退回'}</Button>
   </form>
 </div>
}

export function Receivable({data,today,open,save,value}){
 const {line,totals,received=0,adjustment}=data
 const old=line.receivable
 const [draft,set]=useState({bill:old?.bill||'',company:old?.company||'',issued:old?.issued||line.source.ordered_at.slice(0,10),
    days:data.term_days??'',amount:adjustment&&!adjustment.excess?(adjustment.suggested/100).toFixed(2):!old&&totals.net>received?((totals.net-received)/100).toFixed(2):'',evidence:'',confirmed:false})
 const field=(key,title,props={})=><label>{title}
  <input value={draft[key]} required onChange={e=>set({...draft,[key]:e.target.value,confirmed:false})} {...props}/>
 </label>
 const block=totals.pending?'尚有售后工单，请先处理。':line.source.status!=='9090'?'等待订单完成。':
    line.invoice?.review?'开票明细有差异，请先复核。':!old&&!totals.net?'本行无可核定的销售净额。':
    received>totals.net?'已核销金额超过当前净额，请先处理退款差异。':''
 const changed=old&&old.net!==totals.net
 const submit=e=>{
  e.preventDefault()
  save('receivable',()=>{
   const amount=value(draft.amount)
   if(amount+received>totals.net||(old&&amount+received>old.principal)||(!old&&!amount))throw Error('请检查实际未收金额与销售净额。')
   if(adjustment&&amount<adjustment.suggested)throw Error('本次调减不能超过退款差额，请核实未收金额。')
   return {...draft,received,amount,days:Number(draft.days)}
  })
 }
 return <section className="sd-section">
  <div className="between"><h3>{line.client} · {line.brand}</h3>{old&&open&&<Button kind="soft" onClick={()=>open(line.client,old.bill)}>在应收池查看</Button>}</div>
  {data.dual&&<p className="sd-hint">已启用双人审批。应收与退回凭证由另一位财务或管理员核准后生效。</p>}
  <p>退款后净额 <strong>{money(totals.net)}</strong>{(old||received>0)&&<> · 本池已核销 {money(received)}</>}</p>
  {!old&&totals.net>received&&<small>按销售净额减已核销金额预填，提交前请按实际未收凭据核实。</small>}
  {old&&<div className="sd-hint">{old.bill} · {old.company} · {old.actor} 于 {old.registered} 核定
    <p>{changed?'调整前余额':'未收余额'} {money(old.principal-received)}</p></div>}
  {!!data.cash_returns?.length&&<details><summary>退回凭证 · {data.cash_returns.length} 笔</summary>
   {data.cash_returns.map(p=><p key={p.ref}>{p.paid_on} · 原收款 {p.original} · 退回流水 {p.ref} · {money(p.amount)} · {p.actor} · {p.evidence}</p>)}
  </details>}
  {adjustment&&<div className="sd-hint">
    本次净额减少 {money(adjustment.reduction)}，按退款先抵未收试算，建议余额 <strong>{money(adjustment.suggested)}</strong>。
    <p>请按实际凭据核定，最多可保留 {money(adjustment.maximum)} 未收。确认前暂停催收，已核销记录保留。</p>
    {adjustment.excess>0&&<p className="sd-error">已核销超出销售净额 {money(adjustment.excess)}，请财务另行核实退款流水，禁止直接覆盖收款。</p>}
  </div>}
  {data.distribution_hold?<p role="alert" className="sd-error">{data.distribution_hold}，暂停确认应收和退回凭证。</p>:adjustment?.excess>0&&!totals.pending&&line.source.status==='9090'&&!line.invoice?.review?
   <ReturnProof {...{data,today,save,value}}/>:block?<p className="sd-error">{block}</p>:(!old||changed)&&<>
   <p className="sub">{changed?'售后已改变应收依据，原单暂停催收，请复核剩余未收金额。':'请先核对到账及退回记录，销售净额不代表实际欠款。仅对有欠款凭据的明细建单。已在吉客云财务单或 ERP 应收中登记过的，请直接认领原单。'}</p>
   <form className="sd-grid" onSubmit={submit}>
     {field('bill','应收明细号',{maxLength:80,readOnly:!!old,placeholder:'每个商品行使用唯一明细号'})}
     {field('company','我方收款主体',{maxLength:120,readOnly:!!old})}
     {field('issued','账期起算日',{type:'date',min:line.source.ordered_at.slice(0,10),max:today,readOnly:!!old})}
     {field('days','账期天数',{type:'number',min:0,max:3650,readOnly:!!line.closed,placeholder:'当日到期填 0'})}
     {field('amount','实际未收金额（元）',{inputMode:'decimal',maxLength:15,placeholder:'扣除已收款和退款'})}
     {field('evidence','核对依据',{maxLength:180,placeholder:'对账单或欠款凭据编号'})}
     <label className="sd-wide sd-ar-check"><input type="checkbox" required checked={draft.confirmed}
        onChange={e=>set({...draft,confirmed:e.target.checked})}/>已核对付款记录、未收余额和收款主体，包括同步范围外的单据，确认没有重复应收</label>
     <Button kind="primary" type="submit" disabled={!draft.confirmed}>{data.dual?'提交应收审批':changed?'确认调整余额':'确认加入应收池'}</Button>
   </form>
  </>}
 </section>
}
