import React,{useState} from 'react'
import {Button,Tag,money} from './ui.jsx'
import {InvoiceTotals} from './SalesFinance.jsx'
import './incomingInvoice.css'

const pieces=n=>Number.isSafeInteger(n)?n+' 件':'—'
const numberOK=s=>/^[A-Za-z0-9][A-Za-z0-9_/-]{0,63}$/.test(s)
const countOK=s=>/^\d{1,9}$/.test(s)

function startingValues(saved,mapping){
 return {
  supplier:saved?.supplier||mapping?.supplier||'',incoming:saved?.incoming||mapping?.incoming||'',
  in_no:saved?.in_no||'',in_qty:String(saved?.in_qty??''),
  in_amount:saved?(saved.in_amount/100).toFixed(2):'',
  receipt_qty:String(saved?.receipt_qty??''),receipt_ref:saved?.receipt_ref||'',
  in_diff_reason:saved?.in_diff_reason||'',in_diff_confirmed:false,reason:saved?.reason||mapping?.reason||'',
  correction_reason:'',confirmed:false
 }
}

export function checkIncoming(p,line,totals,value){
 const name=p.incoming.trim(), number=p.in_no.trim()
 const different=!!name&&name!==line.source.goods_name
 const qtyOK=countOK(p.in_qty)&&Number(p.in_qty)>0
 const received=!!(p.receipt_qty||p.receipt_ref.trim())
 const receivedOK=countOK(p.receipt_qty)&&!!p.receipt_ref.trim()
 const diff=qtyOK&&(Number(p.in_qty)!==line.source.qty||
    (receivedOK&&Number(p.receipt_qty)!==Number(p.in_qty)))
 let amount=null
 try{amount=value(p.in_amount,true)}catch{}
 const errors=[]
 if(number&&!numberOK(number))errors.push('票号以字母或数字开头，可含短横线、下划线或斜杠。')
 if(p.in_qty&&!qtyOK)errors.push('票面数量须为正整数。')
 if(received&&!receivedOK)errors.push('实际收货件数和收货凭证号需一起填写。')
 if(p.in_amount&&amount==null)errors.push('金额请填写非负数，最多两位小数。')
 else if(p.in_amount&&amount!==totals.supply_total)errors.push('本行票面金额应与供货额 '+money(totals.supply_total)+' 一致。')
 if(line.name_map&&(line.name_map.supplier!==p.supplier.trim()||line.name_map.incoming!==name))
   errors.push('供应商或品名与四方映射不符，请先核对映射。')
 const ready=!!(p.supplier.trim()&&name&&number&&qtyOK&&amount!=null&&!errors.length&&
   (!different||p.reason.trim())&&(!diff||(p.in_diff_reason.trim()&&p.in_diff_confirmed))&&
   (!line.incoming_invoice||p.correction_reason.trim()))
 return {ready,different,diff,errors,entry:ready&&p.confirmed?{
   supplier:p.supplier.trim(),incoming:name,in_no:number,in_qty:Number(p.in_qty),in_amount:amount,
   ...(received?{receipt_qty:Number(p.receipt_qty),receipt_ref:p.receipt_ref.trim()}:{}),
   ...(diff?{in_diff_reason:p.in_diff_reason.trim(),in_diff_confirmed:true}:{}),
   ...(line.incoming_invoice?{correction_reason:p.correction_reason.trim()}:{}),
   reason:p.reason.trim(),confirmed:true
 }:null}
}

function Record({ticket:t,mapping}){
 return <div className="incoming-record">
   <strong>{t.supplier||mapping?.supplier||'未记录供应商'} · {t.in_no}</strong>
   <div>{t.incoming} · {pieces(t.in_qty)} · {money(t.in_amount)}</div>
   {t.reason&&<p>品名核对依据　{t.reason}</p>}
   {t.receipt_ref&&<p>实际收货 {pieces(t.receipt_qty)} · 凭证 {t.receipt_ref}</p>}
   {t.in_diff_reason&&<p>数量差异　{t.in_diff_reason}</p>}
   {t.correction_reason&&<p>更正原因　{t.correction_reason}</p>}
   <small>{t.actor} · {t.day}</small>
 </div>
}

function Entry({line,totals,save,value,cancel}){
 const saved=line.incoming_invoice, mapping=line.name_map
 const [p,set]=useState(()=>startingValues(saved,mapping))
 const {different,errors,diff,ready,entry}=checkIncoming(p,line,totals,value)
 function change(k,v){
   set({...p,confirmed:false,...(!['confirmed','in_diff_confirmed'].includes(k)?{in_diff_confirmed:false}:{}),[k]:v})
 }
 function field(k,label,placeholder='',inputMode='text',maxLength=120,locked=false){
   return <label>{label}
     <input value={p[k]} maxLength={maxLength} autoComplete="off" placeholder={placeholder}
       inputMode={inputMode} readOnly={locked} onChange={e=>change(k,e.target.value)}/>
   </label>
 }
 return <form className="incoming-form" aria-label="登记上游进项票" onSubmit={e=>{
    e.preventDefault()
    if(entry)save('incoming_invoice',()=>entry)
 }}>
   <div className="sd-grid">
    {field('supplier','供方名称','按票面填写','text',120,!!mapping)}
    {field('in_no','进项票号','保留前导零','text',64)}
    <div className="sd-wide">
     {field('incoming','进项票面品名','按票面原文填写，保留规格和型号','text',120,!!mapping)}
    </div>
    {mapping&&<small className="sd-wide">供方和进项品名取自已确认的四方映射，请与实票核对。</small>}
    {different&&<div className="sd-error sd-wide">
      <b>原单与进项品名不同</b>
      <p>原单「{line.source.goods_name}」 / 进项「{p.incoming.trim()}」</p>
      {field('reason','品名核对依据','请说明如何根据货号、条码、规格或合同确认是同一商品','text',200)}
    </div>}
    {field('in_qty','票面数量（件）',pieces(line.source.qty)+' 为原单数量','numeric',9)}
    {field('in_amount','本行票面金额（元）','供货额 '+money(totals.supply_total),'decimal',15)}
    {field('receipt_qty','实际收货件数（选填）','有收货凭证时登记','numeric',9)}
    {field('receipt_ref','收货凭证号（有实收时必填）')}
    {diff&&<div className="sd-wide sd-error">
      <p>票面 {pieces(+p.in_qty)} · 原单 {pieces(line.source.qty)}{countOK(p.receipt_qty)&&' · 实收 '+pieces(+p.receipt_qty)}</p>
      {field('in_diff_reason','数量差异原因','说明票面数量与原单或实收不同的原因','text',200)}
      <label className="incoming-tick"><input type="checkbox" checked={p.in_diff_confirmed}
       disabled={!p.in_diff_reason.trim()||!p.in_amount||!!errors.length} onChange={e=>change('in_diff_confirmed',e.target.checked)}/>
       已核对供货金额并确认数量差异</label>
    </div>}
    {saved&&<div className="sd-wide">{field('correction_reason','更正原因','必填，原记录将保留','text',200)}</div>}
   </div>
   {errors.length>0&&<p role="alert" className="sd-error">{errors.join(' ')}</p>}
   <label className="incoming-tick"><input type="checkbox" checked={p.confirmed} disabled={!ready}
     onChange={e=>change('confirmed',e.target.checked)}/>已核实供方发票、商品规格、数量及金额，确认对应本行商品</label>
   <div className="row">
     <Button kind="primary" disabled={!entry} type="submit">{saved?'保存进项更正':'保存进项票'}</Button>
     {saved&&<Button onClick={cancel}>取消更正</Button>}
   </div>
 </form>
}

export default function IncomingInvoice({data,save,value,edit,openNames}){
 const {line,totals,invoice_groups=[]}=data
 const [correct,setCorrect]=useState(false)
 if(!data.rights.finance||!line)return null
 const saved=line.incoming_invoice, t=saved||(line.invoice?.in_no?line.invoice:null)
 const mapping=line.invoice?.name_map||line.name_map
 const groups=(invoice_groups||[]).filter(g=>g.side==='in'&&g.number===t?.in_no?.toUpperCase())
 const verified=groups.some(g=>g.verified)
 const none=line.invoice_need==='none'
 const blocked=line.closed?'已关账':line.hold?'原单待复核':
   data.pending_adjustment||data.adjusted?'有跨期调整':line.source.status!=='9090'?'请先完成订单':
   totals.pending?'请先处理售后':line.invoice||line.invoice_history?.some(i=>i.issued)?'已关联下游票据':
   verified?'整票已确认':''
 const canEdit=!!edit&&!blocked
 const product=mapping?.product
 return <section className="sd-section incoming-panel" aria-label="上游进项与品名">
   <div className="between">
    <h3>上游进项票</h3>
    <Tag tone={verified?'green':t?'blue':'amber'}>{verified?'整票已核对':groups.some(g=>g.issue)?'整票待复核':t?(groups.length?'已登记 · 待核整票':'已登记'):'待收票'}</Tag>
   </div>
   <p className="sub">{none?'下游无需开票。':''}可单独登记供方发票，无需填写客户抬头或销项品名。保存后不生成下游开票申请。</p>
   <div className="incoming-compare">
     <div><small>销售单原名 · {line.sku}</small><strong>{line.source.goods_name||'原单缺品名'}</strong></div>
     <div><small>进项票面品名</small><strong>{t?.incoming||mapping?.incoming||'待登记'}</strong>
      {t&&<Tag tone={t.incoming===line.source.goods_name||saved||mapping?'green':'amber'}>{t.incoming===line.source.goods_name?'品名一致':saved||mapping?'异名已核对':'异名待核对'}</Tag>}
      {!t&&mapping&&<small>已映射，待核实票</small>}
     </div>
     <div><small>原单数量 · 供货总额</small><strong>{pieces(line.source.qty)} · {money(totals.supply_total)}</strong></div>
     {product&&<div><small>吉客云库存</small><strong>{product.name} · {product.spec}</strong></div>}
     {mapping&&<div><small>台账品名</small><strong>{mapping.ledger}</strong></div>}
     {mapping&&<div><small>映射的销项品名</small><strong>{mapping.outgoing}</strong></div>}
   </div>
   {t&&<Record ticket={t} mapping={mapping}/>}
   {saved?.history?.length>0&&<details><summary>更正前记录（{saved.history.length}）</summary>
    {saved.history.map((old,i)=><Record key={i} ticket={old}/>)}
   </details>}
   {blocked&&<p className="sub">{blocked}，进项明细仅供查看。</p>}
   {canEdit&&(!saved||correct)&&<Entry {...{line,totals,save,value}} cancel={()=>setCorrect(false)}/>}
   {canEdit&&saved&&!correct&&<div><Button onClick={()=>setCorrect(true)}>更正进项票</Button></div>}
   {!!groups.length&&!correct&&<InvoiceTotals {...{groups,save,value}} edit={!!edit&&!line.hold&&!data.pending_adjustment}/>}
   {openNames&&!correct&&<div className="row">
     <Button kind="soft" onClick={openNames}>{mapping?'查看四方品名':'核对四方品名'}</Button>
     <small>需要单独指定台账名或下游票名时使用。请先保存已填写的进项资料。</small>
   </div>}
 </section>
}
