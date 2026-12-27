import InvoicePath from './InvoicePath.jsx'
import React, {useState} from 'react'
import {Button, Tag, money} from './ui.jsx'
import {NameSummary} from './FourNames.jsx'
import InvoiceEvents from './InvoiceEvents.jsx'
import './invoice-check.css'

const validNo = no => /^[A-Za-z0-9][A-Za-z0-9_/-]{0,63}$/.test(no.trim())
const validQty = qty => /^\d+$/.test(qty) && +qty > 0 && +qty <= 999999999
const pieces = qty => Number.isInteger(qty) ? qty + ' 件' : '—'

function Fact({label,children}){
 return <div className="ic-fact"><small>{label}</small><strong>{children || '—'}</strong></div>
}

function NewTitle({save,preset=''}){
 const [title,setTitle]=useState(preset), [tax,setTax]=useState('')
 const valid=!tax.trim() || /^[A-Za-z0-9]{8,24}$/.test(tax.trim())
 return <div className="sd-grid">
   <label>抬头名称<input value={title} onChange={e=>setTitle(e.target.value)} maxLength={120}/></label>
   <label>税号 · 专票必填<input value={tax} onChange={e=>setTax(e.target.value.toUpperCase())} maxLength={24}/></label>
   {!valid&&<small role="alert" className="sd-wide">税号需为 8 至 24 位字母或数字。</small>}
   <Button disabled={!title.trim()||!valid} onClick={()=>save('title',()=>({title:title.trim(),tax:tax.trim()}))}>保存抬头</Button>
 </div>
}

function KindAndTitle({actual,titles,locked,p,change,requested}){
 return <div className="sd-grid">
  <label>{actual?'实际抬头':'客户抬头'}
   <select disabled={!!requested} value={p.title_id} onChange={e=>change({title_id:e.target.value})}>
    <option value="">请选择抬头</option>
    {titles.map(t=><option key={t.id} value={t.id}>{t.title} {t.tax}</option>)}
   </select>
  </label>
  <fieldset className="ic-kinds" disabled={locked}>
   <legend>{actual?'实际票种':locked?'票种 · 沿用对账单':'票种'}</legend>
   {['普票','专票'].map(kind=><label key={kind}><input type="radio" name="ic-kind"
     value={kind} checked={p.kind===kind} onChange={()=>change({kind})}/>{kind}</label>)}
  </fieldset>
 </div>
}

function Details({incoming=false,no,name,qty,amount}){
 return <>
  <Fact label={incoming?'上游发票号码':'下游发票号码'}>{no}</Fact>
  <Fact label="票面品名">{name}</Fact>
  <Fact label="开票数量">{pieces(qty)}</Fact>
  <Fact label="开票金额">{money(amount)}</Fact>
 </>
}

function TicketFields({actual,p,change}){
 const party=actual?'下游':'上游'
 const field=(key,label,inputMode,maxLength=120)=><label>{party}{label}
   <input value={p[key]} required={!key.startsWith('receipt_')} autoComplete="off" maxLength={maxLength} inputMode={inputMode}
     onChange={e=>change({[key]:e.target.value})}/>
 </label>
 return <>
   {field('no','发票号码','text',64)}
   {field('name','发票品名','text')}
   {field('qty','开票数量','numeric',9)}
   {field('amount','开票金额（元）','decimal',15)}
   {!actual&&<>
    {field('receipt_qty','实际收货件数（选填）','numeric',9)}
    {field('receipt_ref','收货凭证号（有实收时必填）','text')}
   </>}
 </>
}

function checkTicket(p,actual,ledger,selected,cents,retain){
 const {row,totals,line}=ledger
 const failures=[]
 if(p.kind==='专票'&&selected&&!selected.tax)failures.push('专票须使用有税号的抬头')
 if(actual){
   if(selected&&['id','title','tax'].some(key=>selected[key]!==line.invoice.title[key]))failures.push('抬头或税号与申请不符')
   if(p.kind&&p.kind!==line.invoice.kind)failures.push('票种与申请不符')
   if(p.no&&p.no.trim().toUpperCase()===line.invoice.in_no.toUpperCase())failures.push('进票与销票号码相同，请核对')
 }
 if(!actual&&(p.receipt_qty||p.receipt_ref)&&(!/^\d{1,9}$/.test(p.receipt_qty)||!p.receipt_ref.trim()))
   failures.push('请成对填写实际收货件数和凭证')
 if(p.no&&!validNo(p.no))failures.push('票号以字母或数字开头，可包含短横线、下划线或斜杠')
 const requiredName=actual?line.invoice.name:line.name_map?.incoming||line.incoming_invoice?.incoming||row.goods_name
 if(p.name&&p.name.trim()!==requiredName)failures.push(actual?'实际销项品名须与申请一致：'+requiredName:line.name_map?'进项品名与已审核映射不一致':'发票品名与台账不一致，请先核对四方品名')
 if(p.qty&&!validQty(p.qty))failures.push('开票数量须为正整数')
 else if(actual&&p.qty&&+p.qty!==line.invoice_qty)failures.push('销项数量应为 '+pieces(line.invoice_qty))
 if(p.amount&&cents==null)failures.push('金额请填写非负数，最多两位小数')
 else if(!retain&&p.amount&&cents!==(actual?totals.net:totals.supply_total)){
   failures.push(actual?'销项金额应等于销售净额 '+money(totals.net):'进项金额应等于供货总额 '+money(totals.supply_total)+'，同票多行差异请使用批量审核')
 }
 return failures
}

export default function InvoiceCheck({data,row,save,readOnly=false,value,openIncoming,openNames}){
 const {line,totals,titles=[]}=data
 const last=line.invoice, issued=last?.issued
 const recheck=!!(last?.review||last?.flags?.length)
 const actual=!!last&&!recheck&&!issued
 const request=line.invoice_request
 const requested=request?.status==='pending'&&!last
 const kind=requested?request.kind:line.invoice_kind||last?.kind||''
 // Actual invoice fields are always blank until keyed from the physical invoice.
 const retain=last?.reversed&&last?.in_face
 const recorded=line.incoming_invoice
 const incoming=retain?last:recorded
 const carry=actual?null:incoming
 const notNeeded=line.invoice_need==='none'&&!last
 const validTitles=titles.filter(t=>kind!=='专票'||!!t.tax)
 const needsTax=kind==='专票'&&!!titles.length&&!validTitles.length
 const [p,set]=useState({title_id:actual?'':String(requested?request.title_id:last?.title?.id||(!line.reselect_title&&validTitles.length===1?validTitles[0].id:'')),kind:actual?'':kind,
   no:carry?.in_no||'',name:carry?carry.incoming:actual?'':line.name_map?.incoming||'',
   qty:carry?String(carry.in_qty):'',amount:carry?(carry.in_amount/100).toFixed(2):'',
   receipt_qty:carry?String(carry.receipt_qty??''):'',receipt_ref:carry?.receipt_ref||'',
   reason:'',confirmed:false,note:requested?request.note||'':last?.note||''})
 if(!data.rights.finance)return null
 const locked=line.closed&&!data.invoice_follow_up
 // A platform outage blocks new approvals and handoffs. It cannot undo a
 // completed handoff, prevent recording an actual invoice, or suppress credits.
 const checkPlatform=!notNeeded&&((!last?.handoff&&!issued)||last?.reversed)
 const platformHold=data.distribution_hold&&!issued?data.distribution_hold:checkPlatform?(line.platform_invoice_hold||data.live?.row?.platform_invoice_hold||''):''
 const block=locked?'该月已关账，仅供查阅。':line.hold?'请先复核原单。':
   row.status!=='9090'?'订单完成后才能申请开票。':totals.pending?'请先处理未完成的售后工单。':
   !row.goods_name?'原单缺少品名，请先核实。':platformHold?platformHold:
   last?.reversed&&!totals.net?'':totals.net<=0||!line.invoice_qty?'本行无可开票的净额或数量。':''
 const canAct=!readOnly&&!!save&&!locked&&!line.hold&&!totals.pending
 const reissue=last?.reversed&&totals.net>0
 const awaitingHandoff=actual&&!last.handoff
 const edit=canAct&&!awaitingHandoff&&!notNeeded&&(!issued||reissue)&&!block&&(!last?.handoff||actual||reissue)
 const filling=edit&&titles.length>0
 const selected=titles.find(t=>t.id===Number(p.title_id))
 const change=patch=>set({...p,confirmed:false,...patch})
 const expected={name:line.name_map?.outgoing||row.goods_name,amount:totals.net,qty:line.invoice_qty}
 const display=edit?expected:last&&{...last,qty:last.out_qty}
 const diff=!actual&&!carry&&validQty(p.qty)&&(Number(p.qty)!==row.qty||
   (!!p.receipt_qty&&Number(p.receipt_qty)!==Number(p.qty)))
 let cents=null
 try{cents=value(p.amount,true)}catch{/* Show bad input beside the ticket before submitting. */}
 const failures=checkTicket(p,actual,{row,totals,line},selected,cents,retain)
 const matched=filling&&selected&&p.kind&&p.no.trim()&&p.name.trim()&&p.qty&&cents!=null&&!failures.length
 const invalidMapping=!last&&line.name_map&&data.alias_options&&(data.alias_options.conflict||!data.alias_options.products.some(product=>
    Object.keys(line.name_map.product).every(k=>product[k]===line.name_map.product[k])))
 const ready=!invalidMapping&&matched&&(!diff||(p.reason.trim()&&p.confirmed))&&(!actual||p.confirmed)
 const submit=()=>{
   if(!ready)return
   const shared={title_id:selected.id,kind:p.kind}
   if(actual)save('invoice_issued',()=>({...shared,out_no:p.no.trim(),name:p.name.trim(),
     qty:+p.qty,amount:cents,confirmed:p.confirmed}))
   else save('invoice',()=>({...shared,name:expected.name,amount:expected.amount,out_qty:expected.qty,
     in_no:p.no.trim(),incoming:p.name.trim(),in_qty:+p.qty,in_amount:cents,
     ...(p.receipt_qty?{receipt_qty:+p.receipt_qty,receipt_ref:p.receipt_ref.trim()}:{}),
     in_diff_reason:carry?carry.in_diff_reason||'':diff?p.reason.trim():'',
     in_diff_confirmed:carry?!!carry.in_diff_confirmed:diff&&p.confirmed,note:p.note.trim()}))
 }
 return <section className="ic-check" aria-label="进销发票核对">
  <div className="between"><h3>进销发票核对</h3><Tag>{notNeeded?'无需开票':platformHold?'需复核':requested?'待财务审核':line.invoice_status}</Tag></div>
  {!notNeeded&&<InvoicePath compact status={platformHold||recheck||reissue?'blocked':issued?'issued':actual?(last.handoff?'handoff':'ready'):requested?'pending':request?.status||'none'}/>}
  {request&&<div className="sd-hint"><strong>{requested?'销售申请':'已退回'} · {request.kind} · {request.title}</strong>
    <div>{request.actor} · {request.day}{request.note&&' · '+request.note}</div>
    {request.reason&&<div>退回原因 · {request.reason}</div>}
    {requested&&!block&&<small>核对进项票后通过审核。如需变更抬头或票种，请在开票池退回申请。</small>}
  </div>}
  {notNeeded?<p className="sd-hint">下游无需开票，仍可独立登记供方进项票。如需开票，请返回销售单调整「下游开票需求」。</p>:
   <p className="sub">{line.client} · 异名须由财务确认同一商品。进票对供货额，销票对售后净额。ERP 仅登记，不对外开票。</p>}
  {!last&&openIncoming&&<div className="row">
    <Button kind="soft" onClick={openIncoming}>{recorded?'查看已登记进项':data.incoming_draft?'核对进项草稿':'单独登记进项票'}</Button>
    {data.incoming_draft&&<small>本行有进项草稿，尚未登记。在这里直接确认进销票会以本次核对为准并清除草稿。</small>}
    {recorded&&<small>供方和进项品名取自已登记的进项发票。更正请到「进项与品名」。</small>}
  </div>}
  <NameSummary mapping={last?.name_map||line.name_map}/>
  {!last&&openNames&&<div className="between sd-hint"><span>开票品名　{line.name_map?.outgoing||row.goods_name}</span>
   <Button kind="link" onClick={openNames}>核对四方品名</Button></div>}
  {!notNeeded&&block&&!last?.flags?.includes(block)&&<p className="sd-error">{block}</p>}
  {recheck&&<p className="sd-error">{last.flags?.join('、')||'售后有变，请复核原申请'}。
    {reissue?'请按当前净额重新申请，原票与红字凭据保留在历史中。':
     issued?'如有差额请先核实红字实票，若无差额可复核原票。':last.handoff?'请核实外部处理结果，再撤回未开申请。':edit?'请按原票重新核对并提交申请。':''}</p>}
  {last&&<div className="sd-hint">
    <strong>{recheck?'原申请':'开票申请'} · {last.kind} · {last.title.title} {last.title.tax}</strong>
    <div>{last.name} · {pieces(last.out_qty)} · {money(last.amount)}{last.note&&' · '+last.note}</div>
    {last.receipt_ref&&<div>实际收货 {pieces(last.receipt_qty)} · 收货凭证 {last.receipt_ref}</div>}
    {last.in_face&&<div>进项整票 {last.in_face.count} 行 · 总额 {money(last.in_face.amount)} · 本行差额 {money(last.in_amount-totals.supply_total)}
     <br/>行金额差异已确认 · {last.in_face.reason} · {last.in_face.actor} · {last.in_face.day}</div>}
    {retain&&<div>重开销票沿用已核实的整票进项和收货凭证。</div>}
    {last.in_diff_confirmed?<div>进票数量差异已确认 · {last.in_diff_reason}<br/>确认人 {last.actor} · {last.day}</div>:
     last.actor&&<small>申请人 {last.actor} · {last.day}</small>}
    {issued?<div>销项票由 {issued.actor} 于 {issued.day} 登记</div>:
      actual&&edit&&<div>收到下游实票后，请按票面独立录入并核对。</div>}
    {recheck&&!issued&&edit&&<div>原进票 {last.in_no||'无票号'} · {last.incoming||'无品名'} · {pieces(last.in_qty)} · {money(last.in_amount)}</div>}
  </div>}
  {awaitingHandoff&&!block&&<p className="sd-hint">待开票 · 交给财务时登记交接流水号和依据，收到实票后再回录。导出文件不会自动交接。</p>}
  <InvoiceEvents {...{line,totals,canAct,save,value,platformHold}}/>
  {edit&&!actual&&!line.closed&&<details open={!titles.length||needsTax}>
   <summary>{needsTax?'专票需补充税号':'新增客户抬头'}</summary>
   {needsTax&&<p>请核实抬头及税号，保存后可在销售单申请专票。原有抬头记录保留。</p>}
   <NewTitle save={save} preset={!line.reselect_title&&needsTax&&titles.length===1?titles[0].title:''}/>
  </details>}
  {filling&&<KindAndTitle {...{actual,titles,p,change,requested}} locked={!actual&&!!kind}/>}
  <div className="ic-grid">
   <div className="ic-column">
    <h4>上游进项票</h4>
    {recorded&&!last?<><Details incoming no={recorded.in_no} name={recorded.incoming} qty={recorded.in_qty} amount={recorded.in_amount}/>
      <small>{recorded.supplier} · {recorded.actor} · {recorded.day}</small>
      {recorded.reason&&<small>品名核对依据 · {recorded.reason}</small>}
      {recorded.receipt_ref&&<small>实收 {pieces(recorded.receipt_qty)} · {recorded.receipt_ref}</small>}
      {recorded.in_diff_reason&&<small>数量差异 · {recorded.in_diff_reason}</small>}</>:
      filling&&!actual&&!carry?<TicketFields {...{actual,p,change}}/>:
      last?<Details incoming no={last.in_no} name={last.incoming} qty={last.in_qty} amount={last.in_amount}/>:<small>尚未登记</small>}
   </div>
   <div className="ic-column ic-ledger">
    <h4>销售台账</h4>
    <Fact label="核对 SKU">{line.sku}</Fact>
    <Fact label="商品品名">{line.name_map?.ledger||row.goods_name}</Fact>
    <Fact label="原单 / 售后净数量">{pieces(row.qty)} / {pieces(line.invoice_qty)}</Fact>
    <Fact label="供货总额">{money(totals.supply_total)}</Fact>
    <Fact label="销售净额">{money(totals.net)}</Fact>
    {totals.refund>0&&<small>已扣退款 {money(totals.refund)}</small>}
   </div>
   <div className="ic-column">
    <h4>{issued||actual?'下游销项票':'下游开票申请'}</h4>
    {notNeeded?<small>无需开票</small>:filling&&actual?<TicketFields {...{actual,p,change}}/>:
     issued?<><Details {...issued} no={issued.out_no}/><small>{issued.kind} · {last.title.title} {last.title.tax}</small></>:
     actual?<small>尚未登记实票</small>:
     display?<><Fact label="申请票种">{edit?p.kind:kind}</Fact>
      <Fact label="申请品名">{display.name}</Fact>
      <Fact label="申请数量">{pieces(display.qty)}</Fact>
      <Fact label="申请金额">{money(display.amount)}</Fact>
      <small>按核对结果生成，尚未登记实票</small></>:<small>{kind||'未选票种'} · 尚无开票申请</small>}
   </div>
  </div>
  {filling&&<>
   {failures.length>0&&<p role="alert" className="sd-error">{failures.join('。')}。</p>}
   {diff&&<div className="sd-error">
    上游开票 {pieces(+p.qty)}，原单 {pieces(row.qty)}{p.receipt_qty&&'，实收 '+pieces(Number(p.receipt_qty))}。仅进票总额一致时可确认差异。
    <label>数量差异原因<input value={p.reason} maxLength={200} onChange={e=>change({reason:e.target.value})}/></label>
    <label className="ic-confirm"><input type="checkbox" checked={p.confirmed}
       disabled={!!failures.length||!p.reason.trim()||cents!==totals.supply_total}
       onChange={e=>change({confirmed:e.target.checked})}/>已核对进票总额并确认数量差异</label>
   </div>}
   {actual?<label className="ic-confirm"><input type="checkbox" checked={p.confirmed}
      disabled={!matched}
      onChange={e=>change({confirmed:e.target.checked})}/>已核对下游实票、抬头及税号</label>:
     <label>开票备注<input value={p.note} maxLength={200} placeholder="选填" onChange={e=>set({...p,note:e.target.value})}/></label>}
   <div className="between">
    <small>{actual?'登记后锁定票面信息。':recorded?'本次沿用已登记进项，核对下游申请后提交。':'请按上游发票填写号码、品名、数量和金额。'}</small>
    <Button kind="primary" disabled={!ready} onClick={submit}>{actual?'登记下游实票':reissue?'提交重开申请':last?'更新原开票申请':requested?'审核通过，加入待开票':'财务确认，加入待开票'}</Button>
   </div>
  </>}
 </section>
}
