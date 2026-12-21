import React,{useState} from 'react'
import {Button,Tag} from './ui.jsx'

const states={pending:'待复核',approved:'已核准',released:'已解除',rejected:'已驳回'}

function Decision({row,type,save,hold,edit,release=false}){
 const [evidence,set]=useState('')
 const [confirmed,check]=useState(false)
 if(!edit)return null
 if(!release&&!row.can_decide)return <p>请由另一位财务或管理员核对凭据。</p>
 const disabled=!evidence.trim()||!confirmed
 const submit=decision=>save(release?'group_release':type+'_decide',()=>({
   request_id:row.id,evidence,confirmed,...(release?{}:{decision})}))
 const name=type==='group'?'归团':'回库'
 return <div className="sd-grid">
   <label className="sd-wide">{release?'解除归团原因':name+'复核依据或驳回原因'}<input value={evidence} maxLength={180}
     onChange={e=>{set(e.target.value);check(false)}}/></label>
   <label className="sd-wide sd-ar-check"><input type="checkbox" checked={confirmed} onChange={e=>check(e.target.checked)}/>
     {release?'解除后将按当前排期重新匹配':'已独立核对'+name+'凭证和订单明细'}</label>
   <div className="sd-wide row">
    {release?<Button disabled={disabled} onClick={()=>submit()}>解除人工归团</Button>:<>
      <Button disabled={disabled} onClick={()=>submit('rejected')}>驳回{name}</Button>
      <Button kind="primary" disabled={disabled||!!hold} onClick={()=>submit('approved')}>核准{name}</Button>
    </>}
   </div>
 </div>
}

function Trail({row}){
 return <small>{row.maker} · {row.day} · {states[row.state]}
   {row.checker&&' · '+row.checker+' '+row.decided}
   {row.evidence&&' · '+row.evidence}
   {row.released_by&&' · '+row.released_by+' '+row.released+' '+row.release_reason}</small>
}

export function GroupEvidence({data,save,edit}){
 const {line,group_history:history=[]}=data
 const [token,select]=useState('')
 const [evidence,set]=useState('')
 const [confirmed,check]=useState(false)
 const choices=line?.group_choices||[]
 const choice=choices.find(c=>c.token===token)
 const active=history.find(h=>h.state==='pending'||h.state==='approved')
 const canChoose=edit&&!line?.hold&&!line?.closed&&!line?.group_match?.code&&!active&&choices.length>0
 if(!line||(!canChoose&&!history.length))return null
 return <details className="sd-hint" open={active?.state==='pending'}>
   <summary>人工归团 · {active?states[active.state]:choices.length+' 个候选商品'}</summary>
   {history.map(r=><div key={r.id}>
     <p>{r.proposal.code} · {r.proposal.name} · SKU {r.proposal.sku} · {r.proposal.warehouse} · {r.proposal.evidence}</p>
     <Trail row={r}/>
     {!line.closed&&r.state==='pending'&&<Decision {...{save,edit}} hold={line.hold} row={r} type="group"/>}
     {edit&&!line.closed&&r.state==='approved'&&data.rights.finance&&<details><summary>更正归团</summary>
       <Decision {...{save,edit}} row={r} type="group" release/></details>}
   </div>)}
   {canChoose&&<div className="sd-grid">
     <label className="sd-wide">候选团次和商品<select value={token} onChange={e=>{select(e.target.value);check(false)}}>
       <option value="">按原始排期凭据选择</option>
       {choices.map(c=><option key={c.token} value={c.token}>{c.code} · {c.name} · {c.sku} · {c.warehouse}</option>)}
     </select></label>
     {choice&&<p className="sd-wide">{choice.starts_at} 至 {choice.ends_at} · {choice.owner}
       {choice.alias&&<strong> · 团 SKU 与订单货号不同，须核对规格对应依据</strong>}
       {choice.price_diff&&<strong> · 核价与团价不同，仍按销售核价统计</strong>}</p>}
     <label className="sd-wide">归团依据<input maxLength={180} value={evidence} placeholder="排期单号、SKU 对应表等"
        onChange={e=>{set(e.target.value);check(false)}}/></label>
     <label className="sd-ar-check sd-wide"><input type="checkbox" checked={confirmed} onChange={e=>check(e.target.checked)}/>
       已核对客户、品牌、下单时间和商品。复核后仅关联原单，不再生成订单或扣库存。</label>
     <Button kind="primary" disabled={!choice||!evidence.trim()||!confirmed}
       onClick={()=>save('group_submit',()=>({token,evidence,confirmed}))}>提交人工归团</Button>
   </div>}
 </details>
}

function Receipt({ticket,n,data,save,edit,today}){
 const [form,set]=useState({received_on:today,warehouse:'',reference:'',tracking:'',qty:'',confirmed:false})
 const field=(k,title,props={})=><label>{title}<input {...props} maxLength={80} value={form[k]}
   onChange={e=>set({...form,[k]:e.target.value,confirmed:false})}/></label>
 const rows=(data.return_history||[]).filter(r=>r.proposal.ticket===n)
 const active=rows.find(r=>['pending','approved'].includes(r.state))
 const matched=form.tracking.trim()===ticket.tracking&&Number(form.qty)===ticket.qty&&form.warehouse.trim()&&form.reference.trim()
 return <div className="sd-hint">
   <strong>工单 {n} · {ticket.kind} · 应退 {ticket.qty} 件</strong>
   <p>{ticket.carrier} · {ticket.tracking}{ticket.replacement&&' · 换出 '+ticket.replacement}</p>
   {rows.map(r=><div key={r.id}>
     <p>{r.proposal.warehouse} · {r.proposal.received_on} · {r.proposal.qty} 件 · 回库凭据 {r.proposal.reference}</p>
     <Trail row={r}/>
     {r.state==='pending'&&<Decision {...{edit,save}} hold={data.line.hold} row={r} type="return"/>}
   </div>)}
   {!active&&edit&&!data.line.hold&&<div className="sd-grid">
     {field('received_on','回库日',{type:'date',max:today,min:ticket.day})}
     {field('warehouse','实收仓库')}{field('tracking','实收物流号')}
     {field('qty','实收件数',{type:'number',min:1,max:ticket.qty})}
     <div className="sd-wide">{field('reference','回库凭证明细号',{placeholder:'每条实收明细使用唯一编号'})}</div>
     {form.qty&&Number(form.qty)!==ticket.qty&&<p className="sd-wide">数量不同，请核查差异或收齐后再登记。</p>}
     <label className="sd-wide sd-ar-check"><input type="checkbox" checked={form.confirmed}
       onChange={e=>set({...form,confirmed:e.target.checked})}/>已按实收凭证核对物流号和收齐件数</label>
     <Button kind="primary" disabled={!matched||!form.confirmed} onClick={()=>save('return_submit',()=>({
       ...form,qty:Number(form.qty),ticket:n}))}>提交回库凭证</Button>
   </div>}
 </div>
}

export function ReturnEvidence({data,save,edit,today}){
 const line=data.line
 if(!line?.expected_return&&!line?.intercepted)return null
 return <details className="sd-section" open={data.return_history?.some(r=>r.state==='pending')}>
  <summary>退货与回库 · 应退 {line.expected_return} 件，已核凭证 {line.verified_return} 件，未核 {line.unverified_return} 件</summary>
  <p className="sub">拦截 {line.intercepted} 件单列。仅退款无需验货，退货、换货按退回物流核对。凭证不改变 ERP 或吉客云库存，以仓库实盘和同步记录为准。</p>
  {line.tickets.map((ticket,i)=>ticket.state==='已确认'&&['退货退款','换货'].includes(ticket.kind)?
    <Receipt key={i} n={i+1} {...{ticket,data,save,edit,today}}/>:null)}
 </details>
}

export function ProofQueue({queue,choose}){
 if(!queue?.count)return null
 return <details className="sd-hint">
  <summary>归团与回库待复核 · {queue.count} 笔</summary>
  <p>全部期间，按提交日排序。{queue.count>queue.items.length?'先显示最早 50 笔。':''}</p>
  {queue.items.map(r=><div className="between" key={r.kind+r.id}>
    <span>{r.day} · {r.maker} · {r.client} · {r.source.order_no} · {r.sku}</span>
    <Button onClick={()=>choose(r.source,'after')}>复核{r.kind} #{r.id}</Button>
  </div>)}
 </details>
}
