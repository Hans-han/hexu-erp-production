import {receiptSamples} from './receiptSamples.js'
import {usesOrderCalendar} from './liveTrade.js'
import {PriceOrigin} from './Calibration.jsx'
import FourNames from './FourNames.jsx'
import {ProductInfo,SaleSummary,SalesApplication} from './SalesOrder.jsx'
import OrderNotes from './OrderNotes.jsx'
import SalesHandoff from './SalesHandoff.jsx'
import PlatformFees from './PlatformFees.jsx'
import BankReconcile from './BankReconcile.jsx'
import {hasModule,canUseFinance,restrictedPreview} from './moduleAccess.js'
import React,{useState} from 'react'
import ArchiveLink from './ArchiveLink.jsx'
import {Button, Drawer, Tabs, Tag, money, WorkspaceContext} from './ui.jsx'
import {api, post, useRead} from './liveApi.js'
import {orderStatus as label,OrderLogistics,ProductSource,SourceFacts,ReviewIssues,OrderDisplayBrand,OriginalGoodsMeta,DistributionTerms} from './OrderSource.jsx'
import NameReview,{NameDesk} from './NameReview.jsx'
import InvoicePool from './InvoicePool.jsx'
import SalesAttribution from './SalesAttribution.jsx'
import InvoiceBatch from './InvoiceBatch.jsx'
import InvoiceCheck from './InvoiceCheck.jsx'
import IncomingInvoice from './IncomingInvoice.jsx'
import {statementRows,csvCell} from './invoiceRows.js'
import {GroupEvidence,ProofQueue,ReturnEvidence} from './SalesProofs.jsx'
import {AdjustmentList,AdjustmentHistory} from './SalesAdjustments.jsx'
import {InvoiceTotals,Receivable} from './SalesFinance.jsx'
import WechatIntake,{canIntake} from './WechatIntake.jsx'
import SalesBatch from './SalesBatch.jsx'
import {PricingRules,LineChecks,SavedCheck,pricingPreview} from './SalesPricingRules.jsx'
import SkuPrice from './SkuPrice.jsx'
import './salesDesk.css'

const path='/api/sales-desk'
const yuan = x => Number.isSafeInteger(x) ? (x/100).toFixed(2) : ''
const amount = x => Number.isSafeInteger(x) ? money(x) : '待填'
function value(raw, optional=false){
  if(!raw && optional)return null
  if(!/^\d{1,12}(\.\d{1,2})?$/.test(raw??''))throw Error('金额和费率需要填写非负数，最多两位小数。')
  const [a,b='']=raw.split('.')
  return Number(a)*100+Number(b.padEnd(2,'0'))
}
const empty = {supply:'',sale:'',client:'',sku:'',starts:'',ends:'',note:''}

function Field({data,set,k,title,placeholder='',money=false,required=false,type='text',choices,list,max,readOnly=false}){
 const input = {value:data[k]??'',required,onChange:e=>set({...data,[k]:e.target.value})}
 return <label>{title}
   {choices?<select {...input}>{choices.map(c=><option key={c}>{c}</option>)}</select>:
     <input {...input} readOnly={readOnly} placeholder={placeholder||(money?'待填':'')} type={type}
      maxLength={k==='q'?250:k==='note'?200:120} max={max} list={list} inputMode={money?'decimal':undefined}/>}
 </label>
}
function fields(data,set){
 return (k,title,rest={})=><Field {...{data,set,k,title,...rest}}/>
}

function CustomerDirectory({data}){
 const dir=data.customer_directory
 const names=new Set([...(dir?.state==='ready'?dir.names:[]),...[...data.rules,...(data.contracts||[])].map(a=>a.client)])
 return <>
  <datalist id="sd-clients">{[...names].filter(Boolean).map(a=><option key={a} value={a}/>)}</datalist>
  {dir&&<small className="sd-wide">{dir.state==='ready'?
    '吉客云客户名录 · '+dir.names.length+' 家'+(dir.complete?'':' · 名录可能不完整')+' · '+dir.observed_at:
    '吉客云客户名录暂不可用，可按原单核对或手填。'}</small>}
 </>
}

function Pricing({data,save,row,choose,edit:canEdit}){
 const [p,edit]=useState({...empty,sku:row?.sku||''})
 const [rate,set]=useState({platform:'',bps:''})
 const f=fields(p,edit),r=fields(rate,set)
 const finance=canEdit&&data.rights.finance
 return <div className="stack">
  <section className="sd-section">
   <h3>客户价目表</h3>
   <p className="sub">同客户、同 SKU 沿用基础价。按下单日优先匹配活动价，含起止日。已登记订单单独保存，改价后不会自动重算。</p>
   {finance&&<fieldset className="sd-grid">
    {f('client','客户',{list:'sd-clients'})}<CustomerDirectory data={data}/>{f('sku','SKU / 货号')}{f('supply','供货单价（元）',{money:true,placeholder:'上游供货价 · 元 / 件'})}{f('sale','对下销售单价（元）',{money:true,placeholder:'给客户的售价 · 元 / 件'})}
    {f('starts','活动开始 · 基础价留空',{type:'date'})}{f('ends','活动结束',{type:'date'})}
    {f('note','定价备注')}
    <div className="row">
     <Button kind="primary" onClick={()=>save('rule',()=>({...p,supply:value(p.supply),sale:value(p.sale)}))}>保存{p.starts?'活动':'基础'}价</Button>
     <Button onClick={()=>edit(empty)}>清空</Button>
    </div>
   </fieldset>}
   {data.rules.length>0&&<div className="table-wrap"><table><thead><tr><th>客户 / SKU</th><th>生效范围</th><th>供货 / 对下</th><th>备注</th><th/></tr></thead>
    <tbody>{data.rules.map((a,i)=><tr key={i}><td>{a.client}<br/>{a.sku}</td><td>{a.starts?a.starts+' 至 '+a.ends:'基础价'}</td>
     <td>{money(a.supply)} / {money(a.sale)}</td><td>{a.note}</td>
     <td>{finance&&<Button onClick={()=>edit({...a,supply:yuan(a.supply),sale:yuan(a.sale)})}>带入</Button>}</td></tr>)}</tbody></table></div>}
   <small>按客户、SKU 与活动开始日保存，同键会更新。仅用于 ERP 对账，不回写吉客云。</small>
  </section>
  <section className="sd-section">
   <h3>平台费率</h3>
   <p className="sub">按对下销售总额估算。未配置的手续费保留待填。</p>
   {finance&&<fieldset className="sd-grid">
    {r('platform','销售平台')}{r('bps','手续费率（%）',{money:true})}
    <Button kind="primary" onClick={()=>save('rate',()=>({...rate,bps:value(rate.bps)}))}>保存平台费率</Button>
   </fieldset>}
   <div className="row">{data.rates.map(a=><Button key={a.platform} onClick={()=>set({platform:a.platform,bps:yuan(a.bps)})}>{a.platform} · {yuan(a.bps)}%</Button>)}</div>
   {!finance&&<small>只读查看。仅授权财务和管理员可维护价目表与费率。</small>}
  </section>
  {finance&&<PricingRules {...{data,save,fields,yuan,value}}/>}
  {row&&<Button onClick={choose}>返回所选订单</Button>}
 </div>
}

function Source({data,filters,search,choose,session}){
 const [q,set]=useState(filters.q)
 const a=data.snapshot
 const review=r=>choose(r,canUseFinance(session)&&data.rights.finance?'price':'sale')
 return <div className="stack">
  <form className="row" onSubmit={e=>{e.preventDefault();search({q,offset:0})}}>
   <input type="search" maxLength={250} title="精确查单可粘贴订单编号和网店订单号，中间用空格或制表符分隔" value={q} placeholder="订单编号、网店订单号、SKU 或商品名" aria-label="搜索销售单" onChange={e=>set(e.target.value)}/>
   <Button type="submit" kind="primary">查订单</Button>
  </form>
  {['ready','stale'].includes(a.state)?<>
   <p className="sub">吉客云{filters.q.trim()?'匹配':'已同步'} {a.total} 行 · 按{usesOrderCalendar(session)?'下单时间':'修改时间'} {a.start} 至 {a.end}。{a.state==='stale'&&'快照超过 24 小时，请核实原单。'}</p>
   {a.resume_at&&<p role="status" className="sd-hint">{a.resume_at} 已保存分段采集进度。当前显示上次完整结果，待采集完成再更新。</p>}
   <div className="table-wrap"><table>
    <thead><tr><th>订单编号 / 网店订单号</th><th>商品 / SKU</th><th>状态</th><th>件数</th><th>商品销售金额</th></tr></thead>
    <tbody>{a.rows.map(r=><tr key={r.line_id}><td><Button kind="link" onClick={()=>choose(r)}>{r.order_no}</Button><br/>网店 {r.web_order_no||'未提供'}<br/>{r.ordered_at.slice(0,10)}</td>
     <td>{r.client||r.distribution?.client||r.source_client||(r.line_id?<Button kind="link" aria-label={'客户待核对，查看订单 '+r.order_no+' '+r.sku} onClick={()=>review(r)}>客户待核对 ›</Button>:'客户待核对')}<br/>{r.goods_name}<br/>{r.sku} {r.spec}
      <ProductSource row={r}/><OrderDisplayBrand row={r} compact/><ReviewIssues issues={r.review_issues} open={r.line_id?()=>review(r):null}/></td>
     <td><OrderLogistics compact row={r} session={session}/></td><td>{r.qty} {r.unit}</td><td>{money(r.sale_cents)}</td></tr>)}</tbody>
   </table></div>
   {!a.rows.length&&<p className="empty">当前{usesOrderCalendar(session)?'下单范围':'修改窗口'}未找到匹配的销售单，请更换查询条件。</p>}
   {a.total>a.limit&&<div className="row">
    <Button disabled={!a.offset} onClick={()=>search({...filters,offset:Math.max(0,a.offset-a.limit)})}>上一页</Button>
    {Math.floor(a.offset/a.limit)+1} / {Math.ceil(a.total/a.limit)}
    <Button disabled={a.next_offset==null} onClick={()=>search({...filters,offset:a.next_offset})}>下一页</Button>
   </div>}
  </>:<p className="empty">吉客云销售快照暂不可用，请检查同步记录。</p>}
 </div>
}

function StaffOrder({data,row,save}) {
 const {line,rules,rates}=data
 const [terms]=useState(data.distribution)
 const day=row.ordered_at.slice(0,10)
 const plans=rules.filter(r=>r.sku===row.sku&&(!r.starts||r.starts<=day&&day<=r.ends))
 const [form,set]=useState(()=>({
   client:plans.some(r=>r.client===row.source_client)?row.source_client:'',
   brand:row.source_brand||'',platform:row.source_platform||'',business_type:'',note:''
 }))
 const match=plans.find(r=>r.client===form.client)
 const f=fields(form,set)
 if(line)return <div className="sd-hint">
   <b>{line.client} · {line.brand} · {line.platform}</b>
   <p>{line.sku} · {line.price_source} · 供货 {money(line.supply)} / 对下 {money(line.sale)}</p>
   <p>已登记，请切换至售后工单。改价、成本和开票资料由财务管理。</p></div>
 if(data.live?.stale||['5010','5020','5030','4121','4122'].includes(row.status))return <p role="alert">订单正在取消、已取消或快照超过 24 小时，暂不能登记。</p>
 if(data.distribution_hold||terms?.token!==data.distribution?.token)return <p role="alert">{data.distribution_hold||'分销关系已变化，请刷新订单。'}</p>
 if(!plans.length)return <p className="sd-hint">该 SKU 在下单日没有适用的客户价格，请联系财务维护价目表后重新读取。</p>
 return <>
  <h3>选择已定价方案</h3>
  <div className="sd-grid">
    <label>下游客户<select value={form.client} onChange={e=>set({...form,client:e.target.value})}>
      <option value="">请选择客户</option>{[...new Set(plans.map(r=>r.client))].map(c=><option key={c}>{c}</option>)}
    </select></label>
    {f('brand','品牌')}{f('platform','销售平台',{list:'sd-platforms'})}{f('business_type','业务类型')}{f('note','备注')}
    <datalist id="sd-platforms">{rates.map(r=><option key={r.platform} value={r.platform}/>)}</datalist>
  </div>
  {match&&(match.sale*row.qty!==row.sale_cents||!match.supply||!match.sale)&&<p role="alert" className="sd-warn">原单销售金额缺失、对下合计不符或存在零价，请由财务核实差异。</p>}
  {match&&<p className="sd-hint">{match.starts?'活动价':'基础价'} · SKU {row.sku} · 供货 {money(match.supply)} / 对下 {money(match.sale)}</p>}
  <Button kind="primary" disabled={!match||!form.platform.trim()||!form.brand.trim()||match.sale*row.qty!==row.sale_cents||!match.supply||!match.sale} onClick={()=>save('line',()=>({
    ...form,sku:row.sku,signature:data.live.signature,distribution_token:terms?.token,supply:match.supply,sale:match.sale,confirm_variance:false
  }))}>按方案登记订单</Button>
 </>
}

function PricingGuide({row,p,draft}){
 function total(raw){
   try{return raw?amount(value(raw)*row.qty):'待填'}catch{return '请核对单价'}
 }
 return <div className="sd-wide ca-totals" aria-label="金额核对参考">
  <div><b>供货核价参考</b> · 供货价 × {row.qty} = {total(p.supply)}<small>不代表实际采购、进项发票或付款。</small>{Number.isSafeInteger(draft?.in_amount)&&<small>独立进项草稿 {money(draft.in_amount)}</small>}</div>
  <div><b>销售核价参考</b> · 销售价 × {row.qty} = {total(p.sale)}<small>销售原额，未扣退款，也未确认应收</small></div>
 </div>
}

function ReconfirmDistribution({token,line,save}){
 const [reason,setReason]=useState('')
 const [checked,setChecked]=useState(false)
 return <div className="sd-hint stack">
   <strong>复核分销关系</strong>
   <span>{line.client} · {line.sku} · {money(line.sale)} × {line.source.qty} 件</span>
   <label>复核依据<input value={reason} maxLength={200} onChange={e=>{setReason(e.target.value);setChecked(false)}} placeholder="填写核对依据，如合同编号"/></label>
   <label><span><input type="checkbox" checked={checked} onChange={e=>setChecked(e.target.checked)}/> 已核对客户、商品、数量及单价。保留原核价和进项凭证，重新选择开票需求及抬头。</span></label>
   <Button kind="primary" disabled={!checked||!reason.trim()} onClick={()=>save('distribution_rebind',()=>({review_key:token,confirmed:checked,reason:reason.trim()}))}>确认沿用原价</Button>
 </div>
}

function priceDraftKey(data){
 return !data?.line&&data?.live?.signature&&JSON.stringify([data.live.signature,data.assignment,data.suggestion,data.customer_price_book,data.distribution])
}

export function Line({data,row,save,pricing,thenIncoming=false,priceInput}){
 const line=data.line
 // Keep draft prices in this workspace only for the same order snapshot.
 const key=priceDraftKey(data)
 const book=data.customer_price_book
 const hint=!line&&data.rights.finance?data.suggestion:null
 // An existing assignment, formal quote or booked price always takes precedence.
 const [terms]=useState(data.distribution)
 const [reviewed,confirmReview]=useState(false)
 const relation=!line&&terms?.linked&&!data.live?.stale?terms:null
 const customer=line?.client??(data.assignment?.client||hint?.client||relation?.client||row.source_client||'')
 const suggested=relation?.consistent&&customer===relation.client&&(!data.assignment||data.assignment.sku===row.sku)&&hint?.sale==null&&!book?.suggested
   ?relation.price_cents:null
 const [initial]=useState(()=>({
   business_type:line?.business_type||'',confirm_variance:false,apply_costs:false,
   client:customer,
   brand:line?.brand??data.assignment?.brand??(hint?.brand||row.source_brand||data.source_calibration?.brand||''),
   platform:line?.platform??data.assignment?.platform??hint?.platform??row.source_platform??'',
   sku:line?.sku??data.assignment?.sku??hint?.sku??row.sku,
   supply:yuan(line?.supply??hint?.supply),sale:yuan(line?.sale??hint?.sale??suggested),freight:yuan(line?.freight),
   packing:yuan(line?.packing),other:yuan(line?.other),note:line?.note||'',stale_ok:false
 }))
 const [p,update]=useState(()=>key&&priceInput?.current?.key===key?priceInput.current.fields:initial)
 function set(next,restoring=false){
   if(!restoring&&(book?.suggested||suggested)&&p.platform.trim()!==next.platform.trim()&&
      next.platform.trim()!==initial.platform.trim()&&next.sale===initial.sale){
     next.sale=''
   }
   if(!restoring&&(p.sku.trim()!==next.sku.trim()||p.client.trim()!==next.client.trim())){
     // A different customer or item must never inherit the previous pair of prices.
     const rule=matchingRule(next)||pricingPreview(data,row,next).contract
     const original=next.sku.trim()===initial.sku.trim()&&next.client.trim()===initial.client.trim()
     next.supply=original?initial.supply:rule?yuan(rule.supply):''
     next.sale=original&&(!(book?.suggested||suggested)||next.platform.trim()===initial.platform.trim())?initial.sale:rule?yuan(rule.sale):''
     if(line&&next.note===initial.note&&!original)next.note=''
   }
   if(['sku','client','brand','platform','supply','sale','note'].some(k=>p[k]!==next[k])){
     next.confirm_variance=false
     confirmReview(false)
   }
   if(p.apply_costs&&['client','brand','platform','business_type','freight','packing','other'].some(k=>p[k]!==next[k]))next.apply_costs=false
   if(key&&priceInput){
     const fields={...next,confirm_variance:false,apply_costs:false,stale_ok:false}
     priceInput.current=Object.keys(initial).some(k=>initial[k]!==fields[k])?{key,fields}:null
   }
   update(next)
 }
 const day=row.ordered_at.slice(0,10)
 const matchingRule=fields=>data.rules.find(a=>a.sku===fields.sku.trim()&&a.client===fields.client.trim()&&(!a.starts||a.starts<=day&&day<=a.ends))
 const reuseBook=!line&&book?.suggested&&p.sale===yuan(book.sale)&&
    ['client','sku','platform'].every(k=>p[k]===initial[k])
 const matched=matchingRule(p)
 const selectedContract=pricingPreview(data,row,p).contract
 const sourceLabels=Object.fromEntries(['supply','sale'].map(k=>{
   const original=p.client.trim()===initial.client.trim()&&p.sku.trim()===initial.sku.trim()&&p[k]===initial[k]
   const same=v=>v&&Number(p[k])===v[k]/100
   return [k,!p[k]?'待补':original?(line?.price_source||hint?.sources[k]||'原单'):
     same(matched)?(matched.starts?'活动价':'基础价'):same(selectedContract)?'合同价':'手动填价']
 }))
 const rate=line?.platform===p.platform.trim()&&line.bps!=null?line:data.rates.find(a=>a.platform===p.platform.trim())
 const f=fields(p,set)
 if(!data.rights.finance)return <StaffOrder {...{data,row,save}}/>
 const lockReason=line?.reviewed_today?'历史单据不可改价，请等待原单重新同步。':
    line?.incoming_invoice?'已登记进项发票，核价已锁定。可在「进项与品名」查看进项凭据。':
    line?.invoice_request?.status==='pending'?'开票申请待审核，请在开票池退回申请后再调整核价。':
    line?.tickets.length||line?.invoice||line?.invoice_history?.some(i=>i.issued)||line?.receivable||['5010','5020','5030','4121','4122'].includes(row.status)?
      '取消中、已取消或已有应收、售后、开票记录的明细已锁定。':''
 const termsChanged=terms?.token!==data.distribution?.token
 const identityConflict=terms&&(!terms.linked||(!terms.consistent&&!terms.manual_review))
 const manual=terms&&!identityConflict&&(!(terms.source_ok??terms.consistent)||!p.sale.trim()||Number(p.sale)!==terms.price_cents/100)
 const wrongCustomer=terms?.linked&&(p.client.trim()!==terms.client||p.sku.trim()!==terms.sku)
 const locked=!!lockReason||termsChanged||!!identityConflict||!!data.distribution_lock
 const compact=hint&&['client','brand','platform','sku'].every(k=>initial[k])&&
    !hint.conflicts.some(issue=>/客户|品牌|平台|货号/.test(issue))
 return <>
  <div className="between ca-heading"><h3>{line?'已登记 · '+line.price_source:'核对订单价格'}</h3>
    <Button kind="link" onClick={pricing}>价目表与费率</Button></div>
  {termsChanged?<p role="alert" className="sd-warn">分销关系已更新，请重新打开订单。</p>:
    identityConflict?<p role="alert" className="sd-warn">{terms.state}，请先在分销客户关系中复核。</p>:
    data.distribution_hold&&<p role="status" className="sd-warn">{data.distribution_hold}</p>}
  <fieldset className="sd-grid" disabled={!!locked} data-price-draft={key&&priceInput?true:undefined}>
    <PriceOrigin suggestion={hint} line={line} priceLabels={sourceLabels} form={p} initial={initial} reset={()=>set({...p,note:initial.note,...Object.fromEntries(['client','brand','sku','platform','supply','sale'].map(k=>[k,initial[k]])),confirm_variance:false},true)}/>
    {line?.price_check?.sale_quote&&<small className="sd-wide">保存时引用{line.price_check.sale_quote.evidence}，供货价单独核对。</small>}
    {line?.price_check?.sale_book_revision&&<small className="sd-wide">保存时引用客户售价档案 #{line.price_check.sale_book_revision}，供货价单独核对。</small>}
    {book&&<div className="sd-wide sd-hint">
      <strong>{book.state!=='match'||['client','sku','platform'].some(k=>p[k]!==initial[k])||(p.sale&&p.sale!==yuan(book.sale))
        ?'价格或归属有差异，需核对':book.suggested?'已引用客户售价':data.live?.stale?'历史售价参考 · 待更新原单':'客户售价参考'} · {money(book.sale)} / {book.unit}</strong>
      <div>{book.client} · {book.channel} · {book.sku} · {book.spec} · {book.starts} 至 {book.ends}</div>
      <small>依据　{book.evidence}　{book.warning}</small>
    </div>}
    {data.assignment&&<p className="sd-wide sd-hint">已带入批量确认的客户、品牌、平台和 SKU。若需变更，请先在批量核价撤销该行归属。</p>}
    <details className="sd-wide ca-party" open={!compact?true:undefined}>
     <summary><strong>{p.client||'待补客户'}</strong>　{[p.brand,p.platform,p.sku].filter(Boolean).join(' · ')}<span>{data.assignment?'查看归属':'修改'}</span></summary>
     <div className="sd-grid">
    {f('client','下游客户',{list:'sd-clients',readOnly:!!data.assignment})}{f('brand','品牌',{readOnly:!!data.assignment})}{f('platform','销售平台',{list:'sd-platforms',readOnly:!!data.assignment})}{f('sku','核对 SKU',{readOnly:!!data.assignment})}
    <CustomerDirectory data={data}/>
    <datalist id="sd-platforms">{data.rates.map(a=><option key={a.platform} value={a.platform}/>)}</datalist>
     </div>
    </details>
    {(!hint||matched&&(p.supply!==yuan(matched.supply)||p.sale!==yuan(matched.sale)))&&<div className="sd-hint between">{matched?<><span>{matched.starts?'活动价':'基础价'} · 供货价 {money(matched.supply)} / 销售价 {money(matched.sale)}</span>
      <Button kind="link" onClick={()=>set({...p,supply:yuan(matched.supply),sale:yuan(matched.sale)})}>应用匹配价格</Button></>:'可手填单行价格。填写客户和 SKU 后会自动匹配价目表。'}</div>}
    <small className="sd-wide">单价 · {row.unit?'元 / '+row.unit:'元 / 订单单位'}</small>
    {f('supply','供货参考价',{money:true})}{f('sale','销售价',{money:true})}
    {!line&&<PricingGuide {...{row,p}} draft={data.incoming_draft}/>}
    <LineChecks {...{data,row,p,set,matched,yuan}}/>
    {wrongCustomer&&<small role="alert" className="sd-wide sd-warn">客户或 SKU 与分销协议不一致，请先核对归属。</small>}
    {f('note','备注',{placeholder:manual?'填写人工复核原因':'修正 SKU 或改价请写明原因'})}
    {manual&&<label className="sd-wide sd-warn"><span>
      <input type="checkbox" checked={reviewed} onChange={e=>confirmReview(e.target.checked)}/> 我已核实价格差异并填写原因。仅保存本行核价，分销价核对通过后再申请开票。
    </span></label>}
    <details className="sd-wide ca-extra" open={line?true:undefined}><summary>业务类型及内部费用{!line&&'（选填）'}</summary>
     <div className="sd-grid">{f('business_type','业务类型',{placeholder:'可选，按内部成本规则填写'})}
      {f('freight','行运费（元）',{money:true})}{f('packing','行包装费（元）',{money:true})}
      {f('other','其他内部成本（元）',{money:true})}</div></details>
    <small className="sd-wide">本次保存按{rate?yuan(rate.bps)+'% 估算手续费':'未配置费率处理，手续费待填'}。运费和费用按整行填写，无费用请输入 0。改价仅保存在 ERP。</small>
    {!line&&data.live?.stale&&<label className="sd-wide"><span><input type="checkbox" checked={p.stale_ok} onChange={e=>set({...p,stale_ok:e.target.checked})}/> 已核实超过 24 小时的原始单据。同步前仅存档，暂不汇总、处理售后或申请开票</span></label>}
    {!locked&&<div className="row sd-wide">
      <Button kind="primary" disabled={!!wrongCustomer||!!manual&&(!reviewed||!p.note.trim())}
        onClick={()=>save('line',()=>({...p,distribution_token:terms?.token,...(manual?{confirm_distribution:reviewed}:{}),signature:data.live?.signature,...(hint?.signature?{prefill_signature:hint.signature}:{}),...(reuseBook?{price_book_revision:book.revision}:{}),supply:value(p.supply),sale:value(p.sale),
          freight:value(p.freight,true),packing:value(p.packing,true),other:value(p.other,true)}))}>{thenIncoming?'保存核价，继续登记进项':'保存订单核价'}</Button>
    </div>}
  </fieldset>
  {locked&&<small>{lockReason}</small>}
  {data.distribution_rebind&&!termsChanged&&<ReconfirmDistribution key={data.distribution_rebind} token={data.distribution_rebind} {...{line,save}}/>}
  {line&&<div className="sd-hint">已保存 · 销售原额 {money(data.totals.gross)} · 供货参考额 {money(data.totals.supply_total)} · 手续费 {amount(data.totals.fee)} · 预计毛利 {amount(data.totals.margin)}
    <SavedCheck line={line} detail/>
    {data.price_history?.length>0&&<details className="ca-price-log">
      <summary>查看改价记录（最近 {data.price_history.length} 次）</summary>
      {data.price_history.map((event,i)=><div key={i}>
        <small>{event.at} · {event.actor}</small>
        {[event.before,event.after].map((v,j)=><p key={j}>{j?'调整后':'调整前'} · {v.client} · {v.sku} · 供货参考价 {money(v.supply)} / 销售价 {money(v.sale)} · {v.price_source}</p>)}
        <small>{event.reason||'匹配已维护的价格'}</small>
      </div>)}
    </details>}
    <p className="sub">已登记售后或费用不完整时暂停估算毛利。</p></div>}
 </>
}

function After({line,save,today,limited=false}){
 const cross=line.closed
 const blank=()=>({kind:'仅退款',state:cross?'已确认':'处理中',qty:'1',refund:'',day:today,carrier:'',tracking:'',replacement:'',note:'',reference:'',ticket:0})
 const [a,set]=useState(blank)
 const f=fields(a,set)
 return <>
  {!cross&&line.tickets.map((t,i)=><div key={i} className="sd-hint">
   <div className="between"><strong>工单 {i+1} · {t.kind} · {t.state}</strong>
   {t.state==='处理中'&&<Button onClick={()=>set({...t,ticket:i+1,refund:yuan(t.refund)})}>更新工单</Button>}</div>
   <p>{t.day} · {t.qty} 件 · {money(t.refund)} · {t.note}{t.reference&&' · 凭据 '+t.reference}</p>
   {t.tracking&&<small>{t.carrier} {t.tracking} {t.replacement&&' / 换出 '+t.replacement}</small>}
  </div>)}
  <div className="between"><h3>{cross?'申请当期售后调整':a.ticket?'更新工单 '+a.ticket:'新增售后工单'}</h3>{a.ticket>0&&<Button kind="link" onClick={()=>set(blank())}>改为新增</Button>}</div>
  <div className="sd-grid">
    {f('kind','类型',{choices:['仅退款','退货退款','拦截','换货']})}{!cross&&f('state','状态',{choices:limited?(a.ticket?['处理中','已取消']:['处理中']):a.ticket?['处理中','已确认','已取消']:['处理中','已确认']})}
    {f('day','发生日期',{type:'date',max:today})}{f('qty','涉及件数',{type:'number'})}{f('refund','拟退 / 已退金额（元）',{money:true})}
    {a.kind!=='仅退款'&&<>
      {f('carrier','物流公司')}{f('tracking',a.kind==='拦截'?'拦截单号':'退回物流单号')}
      {a.kind==='换货'&&f('replacement','换出物流单号')}
    </>}
    {f('reference',cross?'售后凭据号（必填）':'售后凭据号（多笔同额退款必填）',{required:cross})}{f('note','售后说明')}
  </div>
  <p className="sub">已确认工单才计入对账。{a.kind==='仅退款'?'仅调整金额。':a.kind==='换货'?'换货退回和换出分别统计，退款填 0。':'退回或拦截成功后再确认。'} 实物数量供核对，不直接修改库存、退款或财务账。</p>
  {cross&&<p>仅提交已经确认的售后，由另一位财务或管理员复核。核准日在当期单独列示，原月净额不变。</p>}
  <div><Button kind="primary" disabled={cross&&(!a.reference.trim()||!a.note.trim())}
    onClick={()=>save(cross?'adjustment_submit':'after',()=>({...a,qty:Number(a.qty),refund:value(a.refund)}))}>
    {cross?'提交跨期售后':'保存售后工单'}</Button></div>
 </>
}

function Invoice(props){
 return <InvoiceCheck {...props} value={value}/>
}

function Preview({row,checks}){
 const [a,set]=useState({supply:'',sale:'',rate:'',freight:'',packing:'',other:''})
 const f=fields(a,set)
 let gross=null, cost=null, fee=null, margin=null, error
 try{
   const sale=value(a.sale,true), supply=value(a.supply,true), rate=value(a.rate,true)
   if(rate>10000)throw Error('费率不能超过 100%')
   if(Math.max(sale,supply)*row.qty>1e13)throw Error('金额超出范围')
   if(sale!==null)gross=sale*row.qty
   if(supply!==null)cost=supply*row.qty
   if(gross!==null&&rate!==null)fee=Number((BigInt(gross)*BigInt(rate)+5000n)/10000n)
   const costs=[cost,fee,value(a.freight,true),value(a.packing,true),value(a.other,true)]
   if(gross!==null&&!costs.includes(null))margin=gross-costs.reduce((x,y)=>x+y,0)
 }catch(e){error=e.message}
 return <>
  <div className="sd-hint">
    <strong>{checks?.registered?'ERP 已登记核价':'尚未登记客户与 SKU 对应价格'}</strong>
    <p>{checks?.registered?'':'客户、品牌、销售平台及单价需由管理员核实。'}
      {checks?.missing_fee?'手续费率待补。':''}{checks?.missing_cost?'成本项待补。':''}
      {checks?.invoice?'已有开票申请。':'尚无开票申请。'}</p>
  </div>
  <h3>单行试算 · {row.qty} 件</h3>
  <p className="sub">当前账号只读，不保存、不提交财务。销售平台和供货价不能由快照推断，费用按整行填写，无费用时填 0。</p>
  <div className="sd-grid">
    {f('supply','供货单价（元）',{money:true,placeholder:'上游供货价 · 元 / 件'})}{f('sale','对下销售单价（元）',{money:true,placeholder:'给客户的售价 · 元 / 件'})}
    {f('rate','手续费率（%）',{money:true})}{f('freight','行运费（元）',{money:true})}
    {f('packing','行包装费（元）',{money:true})}{f('other','其他内部成本（元）',{money:true})}
  </div>
  {error?<p role="alert">{error}</p>:<div className="sd-hint">
    <p>供货额 {amount(cost)} · 对下销售额 {amount(gross)} · 手续费 {amount(fee)}</p>
    <strong>预计毛利 {amount(margin)}</strong>
    <p className="sub">对下销售额减供货额、手续费、运费、包装费与其他成本。仅按正常销售试算，售后另核。</p>
  </div>}
 </>
}

function Recheck({line,today,save}){
 const [order,setOrder]=useState(''),[evidence,setEvidence]=useState(''),[confirmed,confirm]=useState(false)
 const matches=order.trim()===line.source.order_no
 const ready=matches&&!!evidence.trim()&&confirmed
 return <form className="sd-section" aria-label="复核历史销售单" onSubmit={e=>{
    e.preventDefault()
    if(ready)save('recheck',()=>({order_no:order.trim(),evidence:evidence.trim(),day:today,source_hash:line.source_hash,confirmed}))
  }}>
  <div className="between"><h3>复核历史销售单</h3><Tag>仅 {today} 有效</Tag></div>
  <p className="sub">请在吉客云中重新查证此商品行。复核后恢复当日对账和导出，{line.closed?'已关账月份仍只读。':'可办理售后和申请开票，不能改价。'}</p>
  <div className="sd-grid">
   <label>吉客云原单号<input required autoComplete="off" value={order} maxLength={120} onChange={e=>{setOrder(e.target.value);confirm(false)}} placeholder="重新输入完整单号"/></label>
   <label>复核凭据<input required autoComplete="off" value={evidence} maxLength={180} onChange={e=>{setEvidence(e.target.value);confirm(false)}} placeholder="原单存档编号或内部路径"/></label>
   {order.trim()&&!matches&&<small role="alert" className="sd-wide">单号与当前商品行不一致，请核对原单。</small>}
   <label className="sd-wide"><span><input type="checkbox" required checked={confirmed} disabled={!matches||!evidence.trim()} onChange={e=>confirm(e.target.checked)}/> 已核对吉客云原单，状态、品名、SKU、件数和金额与登记时一致，订单未取消。</span></label>
   <Button kind="primary" type="submit" disabled={!ready}>确认今日复核</Button>
  </div>
 </form>
}

function exportCsv(rows,invoices,start,end,groups,batch='',filenames){
 const records=statementRows(rows,invoices,label,groups)
 const blob=new Blob(['\ufeff',records.map(r=>r.map(csvCell).join(',')).join('\r\n')],{type:'text/csv;charset=utf-8'})
 const a=document.createElement('a')
 a.href=URL.createObjectURL(blob)
 a.download=(invoices?'进销发票三方复核':filenames?.statement||'销售与售后对账')+'_'+start+'_'+end+batch+'.csv'
 a.click()
 setTimeout(()=>URL.revokeObjectURL(a.href),2000)
}

function TicketType({r,edit,save}){
 if(r.invoice_need==='none')return <strong>无需开票</strong>
 const change=kind=>save('invoice_kind',()=>({line_id:r.source.line_id,kind}))
 if(!edit||r.closed||r.hold||r.invoice||r.invoice_request?.status==='pending')return <strong>{r.invoice_kind||'未选'}</strong>
 return <div className="sd-kinds" role="radiogroup" aria-label={r.source.order_no+' '+r.sku+' 开票种类'}>
   {['普票','专票'].map(kind=><label key={kind}>
     <input type="radio" name={'kind-'+r.source.line_id} checked={r.invoice_kind===kind}
       value={kind} onChange={()=>change(kind)}/>{kind}
   </label>)}
   {r.invoice_kind&&<Button kind="link" onClick={()=>change('')}>清除</Button>}
 </div>
}

function TicketStatus({r,edit,choose}){
 if(r.invoice_need==='none'&&!r.invoice)return <span>下游无需开票</span>
 const inactive=r.hold||r.closed||!edit||r.invoice?.issued
 const blocked=r.pending||r.net<=0||!r.invoice_qty||r.source.status!=='9090'
 const state=r.hold?'原单暂停':r.invoice_status
 const action=r.invoice?.issued&&r.invoice.review&&edit&&!r.hold&&!r.closed?'复核更正':inactive?'查看核对':
   blocked?'查看原因':r.invoice_request?.status==='pending'?'审核申请':!r.invoice?'财务核票':r.invoice.review?'重新核对':'核对销项票'
 return <div className="sd-ticket-state">
   <span className={r.hold||r.invoice?.review||state==='已核差异'?'sd-warn':state==='三方一致'?'sd-match':''}>{state}</span>{r.invoice?.issued&&<small>行级核对</small>}
   <Button kind="link" onClick={()=>choose(r.source,'invoice')}>{action}</Button>
 </div>
}

function GroupMatch({match}){
  if(!match)return null
  return <div className="sub">{match.code?(match.manual?'人工归团 ':'团次 ')+match.code+' · '+match.name+' · '+match.warehouse:match.status}
    {match.price_diff&&<strong className="sd-warn"> · 核价与团价不同</strong>}</div>
}

function PeriodSummary({range,report}){
 const url=path+'?'+new URLSearchParams({...range,view:'period_summary'})
 const {data,error,loading,retry}=useRead(url)
 const changed=data&&(data.version!==report.version||data.matched!==report.matched)
 return <div aria-live="polite">
   {loading&&<p>正在核对全部批次…</p>}
   {error&&<p role="alert">{error} <Button onClick={retry}>重试</Button></p>}
   {changed&&<p role="alert">销售记录已变化，请重新查询后汇总。</p>}
   {data&&!changed&&<>
     <p><strong>全部批次 · 纳入 {data.included} / {data.matched} 行</strong> · 待核原单 {data.held} 行未计入</p>
     {data.summary?<p>销售 {money(data.summary.gross)} − 已确认退款 {money(data.summary.refund)} = <strong>净额 {money(data.summary.net)}</strong> · 供货 {money(data.summary.supply_total)}</p>
       :<p>暂无可核对的金额</p>}
     <small>按下单日期和查询关键词汇总。跨期调整另列，不受本批开票筛选影响。</small>
   </>}
 </div>
}

function Report({range,data,busy,choose,edit,download,save,fromSource,onCollection,changeBatch}){
 const s=data.summary
 const [whole,showWhole]=useState(false)
 const [offset,page]=useState(0)
 const [filter,show]=useState('all')
 const toggle=name=>{show(filter===name?'all':name);page(0)}
 if(!data.rows.length)return <section className="sd-section">
   <h3>当前范围内没有已核价的销售明细</h3>
   {data.rights.source&&edit?<><p>先从吉客云销售单选择商品行，核对客户、供货价和销售价并保存。{data.rights.finance?'回到这里就能逐行勾选普票或专票。':''}</p>
    <div><Button kind="soft" onClick={fromSource}>从销售单登记</Button></div></>:
    <p>请调整日期、关键词，或联系财务先登记销售单。</p>}
  </section>
 const usable=data.rows.filter(r=>!r.hold)
 const invoices=usable.filter(r=>r.invoice), checks=data.rows.filter(r=>r.hold&&r.reviewable)
 const unverified=data.rows.filter(r=>!r.price_check?.contract)
 const variances=data.rows.filter(r=>r.price_check?.issues?.length&&!r.price_check.confirmed)
 const rows=filter==='invoices'?invoices:filter==='checks'?checks:filter==='unverified'?unverified:filter==='variances'?variances:data.rows
 return <>
  {data.matched>data.rows.length&&<div className="sd-hint">
    <div className="row">
      <Button disabled={!data.segment} onClick={()=>changeBatch(data.segment-1)}>上一批</Button>
      <strong>第 {data.segment+1} / {Math.ceil(data.matched/data.batch_size)} 批 · 共 {data.matched} 行</strong>
      <Button disabled={(data.segment+1)*data.batch_size>=data.matched} onClick={()=>changeBatch(data.segment+1)}>下一批</Button>
    </div>
    当前第 {data.segment*data.batch_size+1}–{data.segment*data.batch_size+data.rows.length} 行。明细筛选和 CSV 仅含本批，Excel 按日期和关键词导出全部批次。
    <Button onClick={()=>showWhole(!whole)}>{whole?'收起全部批次汇总':'汇总全部批次'}</Button>
    {whole&&<PeriodSummary key={data.version} range={range} report={data}/>}
  </div>}
  {data.held>0&&<p className="sd-error" role="alert">有 {data.held} 行未纳入汇总和导出，表内保留登记时金额。{edit&&checks.length>0?'其中 '+checks.length+' 行可凭吉客云原单复核。':'请核实吉客云原单或联系财务。'}</p>}
  {!!usable.length&&<div className="sd-hint">
    <strong>{data.matched>data.rows.length&&'本批 · '}纳入汇总 · {usable.length} 行 · 销售 {money(s.gross)} − 已确认退款 {money(s.refund)} = 净额 {money(s.net)}</strong>
    <p>供货 {money(s.supply_total)} · 手续费估算 {amount(s.fee)} · 运费 {amount(s.freight)} · 包装 {amount(s.packing)} · 其他 {amount(s.other)}</p>
    <small>已确认退回或拦截 {s.in_qty} 件 · 换出 {s.out_qty} 件 · 处理中 {s.pending} 单。费用缺项时合计待填。</small>
  </div>}
  {data.rights.finance&&<div className="row">
    {!!unverified.length&&<Button onClick={()=>toggle('unverified')}>{filter==='unverified'?'全部订单行':'未核合同（'+unverified.length+'）'}</Button>}
    {!!variances.length&&<Button onClick={()=>toggle('variances')}>{filter==='variances'?'全部订单行':'核价差异待确认（'+variances.length+'）'}</Button>}
    {edit&&checks.length>0&&<Button kind="soft" onClick={()=>toggle('checks')}>{filter==='checks'?'全部订单行':'只看可复核（'+checks.length+'）'}</Button>}
    {invoices.length>0&&<Button onClick={()=>toggle('invoices')}>{filter==='invoices'?'全部订单行':'只看开票申请（'+invoices.length+'）'}</Button>}
    <Button disabled={!usable.length} onClick={()=>download(false)}>{data.matched>data.rows.length?'导出本批对账单':'导出对账单'}</Button>
    <Button disabled={data.matched>20000} onClick={()=>download('statement')}>导出对账单 Excel（全部批次）</Button>
    <Button kind="primary" onClick={()=>download('excel')}>导出待开票 Excel（全部批次）</Button>
    <Button disabled={!invoices.length} onClick={()=>download(true)}>{data.matched>data.rows.length?'导出本批开票复核表':'导出开票复核表'}</Button>
  </div>}
  {data.rights.finance&&data.matched>20000&&<p className="sub">全期对账单最多 20,000 行，请缩小下单日期或补充关键词。</p>}
  {data.rights.finance&&!!usable.length&&<div className="sub sd-kinds-summary">
    <p>待开票 Excel 按下单日期和关键词导出全部批次，排除已交接、已开票及异常申请。导出不会登记交接或开票。</p>
    <strong>开票种类</strong> · 普票 {usable.filter(r=>r.invoice_kind==='普票').length} 行 · 专票 {usable.filter(r=>r.invoice_kind==='专票').length} 行 · 无需开票 {usable.filter(r=>r.invoice_need==='none').length} 行 · 未选 {usable.filter(r=>!r.invoice_kind&&r.invoice_need!=='none').length} 行
    <p>{edit?'逐行勾选后自动保存，提交申请后锁定。':''}三方核对逐行比对进票、台账和销票。整票金额另按票号跨期核对。</p>
  </div>}
  {data.rights.finance&&edit&&<InvoiceBatch data={data} save={save} busy={busy} choose={choose}/>}
  {data.rights.finance&&<InvoiceTotals groups={data.invoice_groups} {...{save,edit,value}}/>}
  <div className="table-wrap sd-statement"><table aria-label="销售对账单">
   <thead><tr><th>订单编号 / 网店订单号 / 客户</th><th>商品 / SKU / 品牌</th><th>销售额</th><th>手续费 / 运费</th><th>售后</th><th>退款后净额</th>{data.rights.finance&&<><th>开票种类</th><th>三方核对</th></>}</tr></thead>
   <tbody>{rows.slice(offset,offset+50).map(r=><tr key={r.source.line_id}>
    <td data-label="订单编号 / 网店订单号 / 客户"><Button kind="link" onClick={()=>choose(r.source,'sale')}>{r.source.order_no}</Button><br/><small>网店 {r.source.web_order_no||'未提供'}</small><br/>{r.client}{r.hold&&<p className="sd-error">{r.hold}</p>}
     {r.hold&&r.reviewable&&edit&&data.rights.finance&&<Button kind="soft" onClick={()=>choose(r.source)}>复核原单</Button>}
     {r.reviewed_today&&<p><Tag>今日已复核</Tag></p>}{r.closed&&<p>已关账</p>}</td>
    <td data-label="商品 / SKU / 品牌">{(r.display?.modified&&r.display.name)||r.name_map?.ledger||r.source.goods_name||'缺品名'}<br/><small>{r.sku} · {r.brand}{r.business_type&&' · '+r.business_type}</small><GroupMatch match={r.group_match}/></td>
    <td data-label="销售额">{money(r.gross)}{data.rights.finance&&<SavedCheck line={r}/>}</td>
    <td data-label="手续费 / 运费">{amount(r.fee)}<br/>{amount(r.freight)}</td>
    <td data-label="售后"><Button kind="link" onClick={()=>choose(r.source,'after')}>{r.closed?(r.has_adjustment?'查看跨期调整':'跨期售后'):r.tickets.length?'退款 '+money(r.refund):r.hold?'查看记录':'正常'}</Button>
      {r.pending>0&&<p>{r.pending} 单处理中</p>}
      {r.expected_return>0&&<p>回库凭证已核 {r.verified_return} / {r.expected_return} 件</p>}</td>
    <td data-label="退款后净额"><strong>{money(r.net)}</strong>
     {r.collection?<div>
       <small>已收 {money(r.collection.gross_received)}{r.collection.returned>0&&<> · 退回 {money(r.collection.returned)} · 净收 {money(r.collection.received)}</>}</small>
       <p>{r.collection.balance!=null?'未收 '+money(r.collection.balance):'未收待复核'}
         {r.collection.excess>0&&<strong className="sd-error"> · 超收 {money(r.collection.excess)}</strong>}</p>
       <small>{r.collection.status}{r.collection.due&&' · '+r.collection.due+' 到期'}</small>
       {onCollection&&<div><Button kind="link" onClick={()=>onCollection(r.client,r.receivable.bill)}>应收池 · {r.collection.owner||(r.collection.balance>0?'待认领':'查看明细')}</Button></div>}
     </div>:<p className="sub">应收未核定</p>}
     {data.rights.finance&&!r.closed&&!r.hold&&<div><Button kind="link" onClick={()=>choose(r.source,'receivable')}>
      {r.receivable?(r.receivable.net!==r.net?'复核应收':'查看应收'):r.net>0?'确认应收':'查看余额'}</Button></div>}</td>
    {data.rights.finance&&<>
     <td data-label="开票种类"><TicketType {...{r,edit,save}}/></td>
     <td data-label="三方核对"><TicketStatus {...{r,edit,choose}}/>
       <Button kind="link" onClick={()=>choose(r.source,'incoming')}>{r.incoming_invoice||r.invoice?'查看进项票':'查看进项与品名'}</Button>
     </td>
    </>}
   </tr>)}</tbody>
  </table></div>
  {rows.length>50&&<div className="row">
    <Button disabled={!offset} onClick={()=>page(offset-50)}>上一页</Button>
    {Math.floor(offset/50)+1} / {Math.ceil(rows.length/50)}
    <Button disabled={offset+50>=rows.length} onClick={()=>page(offset+50)}>下一页</Button>
  </div>}
 </>
}

const sourceCostStates={verified:'已核算',unsettled:'吉客云尚未核算',missing:'缺少已核算出库明细',manual:'管理员已修正',conflict:'出库成本来源冲突'}
const purchaseReceiptState={awaiting_purchase:'采购未关联，收货待核',unlinked:'收货凭据未关联',invalid_source:'收货来源校验失败',
 conflict:'收货凭据冲突',partial:'部分收货已核',received:'收货已核'}
const purchaseInvoiceState={awaiting_purchase:'采购未关联，进项待核',unlinked:'供应商进项未关联',invalid_source:'进项来源校验失败',
 conflict:'供应商进项冲突',pending_receipt:'待核足量收货',pending_confirmation:'待核已登记进项',linked:'供应商进项已关联'}
function PurchaseFlow({flow,unit}){
 if(!flow)return null
 const {receipt,invoice}=flow
 return <div className="sd-refs" aria-label="收货及进项来源链">
  <section aria-label="收货来源"><h5>收货 / 采购入库</h5><Tag>{purchaseReceiptState[receipt.state]||'收货待核'}</Tag>
   {Number.isSafeInteger(receipt.qty)&&<p>已核 {receipt.qty} / {receipt.expected} {unit||'订单单位'}</p>}
   {receipt.documents?.map(d=><small key={d.number+':'+d.line_ref}>{d.day} · {d.number} / {d.line_ref} · {d.qty} {unit} · 凭据 {d.evidence_ref}</small>)}
   {receipt.state==='unlinked'&&<small>不能凭库存快照或手填收货备注认定已收货。</small>}
  </section>
  <section aria-label="供应商进项来源"><h5>供应商进项</h5><Tag>{purchaseInvoiceState[invoice.state]||'供应商进项待核'}</Tag>
   {invoice.state==='linked'&&<small>{invoice.supplier_name} · {invoice.number} / {invoice.line_ref} · 凭据 {invoice.evidence_ref}</small>}
   {invoice.state==='unlinked'&&<small>未找到该采购明细与正式进项的逐行对应，不代表没有来票。</small>}
  </section>
 </div>
}
function SourceCalibration({data,edit,save}){
 const c=data.source_calibration
 const [amount,setAmount]=useState('')
 const [reason,setReason]=useState('')
 const [mapping,setMapping]=useState({supplier_code:'',brand:'',reason:''})
 if(!c)return null
 const valid=/^\d{1,10}(\.\d{1,2})?$/.test(amount.trim())
 const [whole,decimal='']=amount.trim().split('.')
 const cents=valid?Number(whole)*100+Number(decimal.padEnd(2,'0')):null
 const costVisible=c.cost_visible===true
 const canEdit=costVisible&&edit&&c.can_override&&!!data.live?.signature
 const canMap=edit&&c.can_map_supplier&&!!data.live?.signature
 return <section className="sd-section stack">
  <div className="between"><h3>吉客云来源校对</h3>{costVisible&&<Tag>{sourceCostStates[c.cost_state]||'待核'}</Tag>}</div>
  <div className="sd-refs">{costVisible&&<span>实际出库成本单价　<b>{c.cost_cents==null?'待核':money(c.cost_cents)}</b></span>}
   {costVisible&&Number.isSafeInteger(c.stock_cost_cents)&&<span>当前仓库库存成本参考　<b>{money(c.stock_cost_cents)}</b>（非该单出库成本）</span>}
   <span>品牌　<b>{c.brand||'待核'}</b>{c.brand_source&&<small> · {c.brand_source}</small>}</span><span>供货方编号或名称　<b>{c.supplier_code||'待核'}</b>{c.supplier_source&&<small> · {c.supplier_source}</small>}</span></div>
  {costVisible&&<p className="sub">{c.cost_source||'未确认成本来源'}。不以当前库存成本、采购报价或销售价替代。</p>}
  {costVisible&&<section className="sd-original" aria-label="采购凭据">
   <div className="between"><h4>采购凭据 · 独立于销售核价</h4><Tag>{c.purchase_state==='verified'?'已匹配':c.purchase_state==='conflict'?'证据冲突':'采购待核'}</Tag></div>
   {c.purchase_state==='verified'&&c.purchase?<div className="sd-refs">
    <span>采购价（含税）　<b>¥{c.purchase.unit_price}</b> / {c.purchase.unit}</span>
    <span>采购单　<b>{c.purchase.order_no}</b> · 明细 {c.purchase.line_ref}</span>
    <span>供货方　<b>{c.purchase.supplier_code}</b>{c.purchase.observed_at&&<small> · 核验 {c.purchase.observed_at}</small>}</span>
    <span>逐单关联凭据　<b>{c.purchase.evidence_ref}</b></span>
   </div>:<p className="sub">{c.purchase_state==='conflict'?'采购关联与当前原单不一致，未沿用旧单价。':'未取得可逐单关联的已审核采购明细；当前报价不能代替实际采购价。'}</p>}
   <PurchaseFlow flow={c.purchase_flow} unit={c.purchase?.unit}/>
   <small>采购、收货和供应商进项分别核对。这里仅展示来源，不自动写入销售核价、出库成本、进项票或收付款。</small>
  </section>}
  {(c.brand_status==='conflict'||c.supplier_status==='conflict')&&<p role="status" className="sd-warn">原单、货品档案或本地供货映射有不同，保留原始资料，待核对。</p>}
  {!!c.supplier_candidates?.length&&!c.supplier_code&&<p className="sub">供货方候选（未确认）：{c.supplier_candidates.join('、')}</p>}
  {costVisible&&c.manual&&<p className="sub">修正依据：{c.manual.reason} · {c.manual.actor} · {c.manual.at}</p>}
  {canEdit&&<details className="sd-original"><summary>管理员本地修正成本</summary>
   <form className="row" onSubmit={e=>{e.preventDefault();if(cents!=null&&reason.trim())save('source_cost_override',()=>({signature:data.live.signature,cost_cents:cents,reason:reason.trim()}))}}>
    <label>实际出库成本单价（元）<input inputMode="decimal" value={amount} onChange={e=>setAmount(e.target.value)} required/></label>
    <label>修正理由<input maxLength={200} value={reason} onChange={e=>setReason(e.target.value)} required/></label>
    <Button kind="primary" type="submit" disabled={cents==null||!reason.trim()}>仅保存到本地 ERP</Button>
   </form>
  </details>}
  {canMap&&<details className="sd-original"><summary>管理员确认供货方映射</summary>
   <p className="sub">仅当仓库、SKU、条码、规格和单位完全相同时复用。保留吉客云原始品牌。</p>
   <form className="row" onSubmit={e=>{e.preventDefault();if(mapping.supplier_code.trim()&&mapping.reason.trim())
    save('source_supplier_mapping',()=>({signature:data.live.signature,...Object.fromEntries(Object.entries(mapping).map(([k,v])=>[k,v.trim()]))}))}}>
    {[['supplier_code','供货方编号或名称'],['brand','缺失时补充的品牌'],['reason','确认依据']].map(([k,label])=><label key={k}>{label}
     <input value={mapping[k]} maxLength={k==='reason'?200:80} required={k!=='brand'} onChange={e=>setMapping({...mapping,[k]:e.target.value})}/></label>)}
    <Button kind="primary" type="submit" disabled={!mapping.supplier_code.trim()||!mapping.reason.trim()}>确认本地映射</Button>
   </form>
  </details>}
 </section>
}

export default function SalesDesk(props){
 const {session,initial,close}=props
 if(initial==='names'&&canUseFinance(session)&&!restrictedPreview(session)&&session.desk_writes?.includes(path))
   return <NameDesk close={close}/>
 return <SalesWorkspace {...props}/>
}

// Track edits on the mounted forms only. Successful saves and explicit cancels
// replace those forms. Search fields, filters and auto-saved ticket types are safe.
function useSalesEdits(view){
 const panel=React.useRef(null)
 const originals=React.useRef(new WeakMap())
 const checked=el=>el.type==='checkbox'||el.type==='radio'
 const value=el=>checked(el)?el.checked:el.value
 function track({target:el,type}){
   if(!el.matches('input,select,textarea')||['file','password','search'].includes(el.type)||el.closest('[data-price-draft],[data-bank-check],[data-tax-export]'))return
   if(!el.closest('.sd-stage,.ip-panel,.order-notes,.platform-fees fieldset')&&view!=='wechat')return
   if(view==='source'||(view==='report'&&!el.closest('.ib')&&!el.matches('textarea')))return
   if(view==='retail'&&!el.closest('.sp-edit'))return
   const fields=originals.current
   if(type==='focus'){
     if(!fields.get(el)?.edited)fields.set(el,{initial:value(el)})
   }else{
     const initial=fields.get(el)?.initial??(checked(el)?el.defaultChecked:el.defaultValue)
     fields.set(el,{initial,edited:true})
   }
 }
 function changed(root=panel.current){
   for(const el of root?.querySelectorAll('input,select,textarea')||[]){
     const field=originals.current.get(el)
     if(field?.edited&&value(el)!==field.initial)return true
   }
   // File imports and bulk selection can populate these without an input event.
   return !!root?.querySelector('.sb-rows input:checked,.sb-assign .sd-ar-check,.ib-shared')||
     Array.from(root?.querySelectorAll('.sb-assign textarea,.ip-panel:not([data-tax-export]) textarea')||[]).some(el=>el.value.trim())
 }
 return {panel,changed,events:{ref:panel,onFocusCapture:track,onChangeCapture:track}}
}

function SalesWorkspace({session,order,close,initial,stage='all',onCollection,batchScope,keyword='',bank=false}){
 const canWrite=!!session.desk_writes?.includes(path)
 const limited=session.role==='sales'
 const staff=['admin','finance','editor','operations','sales'].includes(session.role)&&!restrictedPreview(session)
 const canReadSource=limited||(staff&&!session.demo)||session.agent_feed
 const finance=staff&&canUseFinance(session)
 const [line,setLine]=useState(order)
 const mappingGuard=React.useRef(null)
 const priceInput=React.useRef(null)
 const handoffFocus=React.useRef(null)
 const moveToHandoffForm=()=>{handoffFocus.current?.scrollIntoView?.({block:'start'});handoffFocus.current?.focus?.({preventScroll:true})}

 const mayLeave=()=>mappingGuard.current?.()!==false
 const [view,tab]=useState(order?'line':initial==='rules'&&finance&&canWrite?'rules':initial==='batch'&&finance&&canWrite?'batch':initial==='wechat'&&!limited&&canIntake(session)?'wechat':initial==='bulk'&&finance&&canWrite?'bulk':initial==='pool'&&finance?'pool':initial==='report'&&staff&&!limited?'report':canReadSource?'source':'report')
 const [previousView,rememberView]=useState(null)
 const workspace=React.useContext(WorkspaceContext)
 const edits=useSalesEdits(view)
 const [section,sub]=useState(()=>{
   if(initial==='after'&&(!limited||hasModule(session,'after')))return 'after'
   if((finance||limited)&&['invoice','receivable'].includes(initial))return initial
   if(finance&&['incoming','aliases'].includes(initial))return initial
   return limited||['sale','notes'].includes(initial)?'sale':'price'
 })
 const [retail,setRetail]=useState({q:'',offset:0})
 const [retailPaused,pauseRetail]=useState(false)
 const [batchPaused,pauseBatch]=useState(false)
 const [reportDraft,protectReport]=useState(false)
 const [filters,search]=useState(batchScope||{q:'',offset:0})
 const [batchExceptions,setBatchExceptions]=useState(true)
 const [batchRows,setBatchRows]=useState([])
 const localCalibration=(session.full_suite||session.localContext==='acceptance')
 const batchRowIndex=batchRows.findIndex(item=>item.line_id===line?.line_id)
 const nextBatchRow=batchRowIndex>=0?batchRows[batchRowIndex+1]:null
 const [range,rangeSet]=useState({start:session.localContext==='acceptance'?'2000-01-01':session.today.slice(0,8)+'01',end:session.today,q:''})
 const [poolRange,setPoolRange]=useState({...range,start:'2000-01-01',q:keyword,status:initial==='bulk'?'ready':stage,offset:0})
 const [form,set]=useState(range)
 const [segment,changeBatch]=useState(0)
 const f=fields(form,set)
 const [notice,say]=useState(''),[problem,fail]=useState(''),[busy,wait]=useState(false)
 const params={view,...(view==='line'?{line_id:line?.line_id}:(view==='source'||view==='batch')?filters:(view==='report'||view==='adjustments')?{...range,segment}:view==='retail'?retail:{})}
 const url=path+'?'+new URLSearchParams(params)
 // A product edit or new price rule must retain the version originally reviewed.
 const auto=['source','retail','batch','report','adjustments'].includes(view)
 const paused=busy||(view==='retail'&&retailPaused)||(view==='batch'&&batchPaused)||
   (view==='report'&&(reportDraft||form!==range))
 const {data:loaded,error,loading,retry}=useRead(['bulk','pool','wechat','platform_fees'].includes(view)?'':url,{auto,paused})
 // Keep the active page, filter and scroll position while checking a saved selection.
 const [receipt,setReceipt]=useState(null)
 const data=loaded&&receipt?.base===loaded?receipt.current:loaded
 async function reloadBatch(){
   const current=await api(url)
   if(!current.rights?.finance||!Array.isArray(current.snapshot?.rows))throw Error('核价清单暂不可用，请稍后核对。')
   setReceipt({base:loaded,current})
 }
 const row=data?.line?.source||data?.live?.row
 // An active hold means the latest snapshot may describe a different product.
 const source=!data?.line?.hold&&data?.live?.row?.line_id===row?.line_id?data?.live?.row:row
 const edit=canWrite&&!!data?.rights.edit
 // Re-read the saved line before opening the supplier form. No invoice is created by pricing.
 const shownSection=section==='priceIncoming'?'price':section
 const costing=['price','incoming','aliases'].includes(shownSection)&&!limited
 const calibrationActive=costing&&view==='line'||['rules','batch'].includes(view)
 React.useLayoutEffect(()=>{workspace?.setSection?.(calibrationActive)},[workspace?.setSection,calibrationActive])
 const tabs=costing?[['price','核价与成本'],...(finance?[['incoming','进项与品名'],['aliases','开票品名对应']]:[])]:[
   ['sale','销售单'],...(finance||limited?[['invoice',limited?'开票申请':'财务开票'],['receivable','应收确认']]:[]),...(!limited||hasModule(session,'after')?[['after','售后工单']]:[])]
 const thenIncoming=shownSection==='price'&&!data?.line&&finance&&data?.rights?.finance&&
   (section==='priceIncoming'||!!data.incoming_draft)
 function switchSection(next){
   if(busy||next===shownSection||!mayLeave())return
   // Only the business form is replaced here. Notes and the local price draft survive a tab change.
   if(!mappingGuard.current&&edits.changed(edits.panel.current?.querySelector('.sd-stage'))&&
      !window.confirm('当前表单尚未保存，确定放弃编辑并切换吗？'))return
   say('');fail('');sub(next)
   return true
 }
 function openHandoff(target,bill){
   if(target==='collect'){
     if(bill&&onCollection&&canLeave())onCollection(data.line.client,bill)
     return
   }
   if(target===shownSection||switchSection(target))window.requestAnimationFrame(moveToHandoffForm)
 }
 function leaveExport(){
   const state=edits.panel.current?.querySelector('[data-tax-export]')?.dataset.taxExport
   return state!=='busy'&&(state!=='dirty'||window.confirm('开票资料尚未导出，确定放弃填写并离开吗？'))
 }
 function jump(key){
   if(key!==view){
     if(view==='line'?!canLeave():!leaveExport()||!mayLeave())return false
   }
   if(key==='adjustments'){
     const period={start:session.today.slice(0,8)+'01',end:session.today,q:''}
     rangeSet(period);set(period);changeBatch(0)
   }
   if(key==='bulk'&&view!=='bulk'&&!(view==='line'&&previousView==='bulk'))setPoolRange(r=>({...r,status:'ready',offset:0}))
   if(key==='pool'&&view==='bulk')setPoolRange(r=>({...r,status:'all',offset:0}))
   if(key==='line'&&view!=='line')rememberView(view)
   say('');fail('');setReceipt(null);protectReport(false);tab(key)
   return true
 }
 function statementForOrder(){
   const day=row.ordered_at.slice(0,10)
   const query={start:day,end:day,q:row.order_no}
   set(query);rangeSet(query);changeBatch(0);jump('report')
 }
 function choose(row,place=view==='source'?'sale':'price'){
   if(!jump('line'))return false
   setLine(row);sub(limited?'sale':place)
   return true
 }
 async function download(invoices){
   if(busy||view!=='report'||!data?.rights.finance)return
   wait(true);fail('');say('')
   try{
     if(invoices==='excel'||invoices==='statement'){
       const full=invoices==='statement'
       const file=await api(path+'?'+new URLSearchParams({...range,...(full?{view:'period_excel',segment:data.segment}:{view:'invoice_excel'})}))
       if(file.version!==data.version||full&&(file.matched!==data.matched||!file.page_check||
          file.page_check!==data.page_check||file.count+file.held!==file.matched)){
         retry();throw Error('订单、收款或复核状态有变化，请刷新核对后再导出。')
       }
       if(file.count){
         const bytes=Uint8Array.from(atob(file.content),c=>c.charCodeAt(0))
         if(bytes[0]!==80||bytes[1]!==75)throw Error('工作簿生成失败')
         const link=document.createElement('a')
         link.href=URL.createObjectURL(new Blob([bytes],{type:'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet'}))
         link.download=file.filename;link.click();setTimeout(()=>URL.revokeObjectURL(link.href),30000)
       }
       if(full){
         say((file.count?'已导出全部批次对账单 '+file.count+' 行，销售净额 '+money(file.total_cents)+'。':'没有已核对的订单行。')+
           (file.held?'已排除 '+file.held+' 行待核原单。':'')+'跨期调整另核。')
         return
       }
       const excluded=Object.entries(file.excluded).map(([reason,n])=>reason+' '+n+' 行').join('、')
       say((file.count?'已导出 '+file.count+' 行 · '+money(file.total_cents)+' · 进项整票待核对 '+file.unchecked+' 行。交付后请逐行登记交接。':'没有可交接的开票申请。')+(excluded?' 已排除 '+excluded:''))
       return
     }
     // A tab can outlive a manual review or an upstream cancellation.
     const current=await api(url)
     if(!current.rights.finance||current.version!==data.version||current.rows.length!==data.rows.length||current.matched!==data.matched||current.segment!==data.segment||
       current.rows.some((r,i)=>['hold','reviewed_today','closed'].some(k=>r[k]!==data.rows[i][k])||
         JSON.stringify(r.collection)!==JSON.stringify(data.rows[i].collection)||
         r.source.line_id!==data.rows[i].source.line_id)){
       retry()
       throw Error('订单或复核状态有变化，已重新读取。请核对后再导出。')
     }
     const rows=current.rows.filter(r=>!r.hold&&(!invoices||r.invoice))
     if(!rows.length)throw Error('没有可导出的订单行。')
     const batch=current.matched>current.rows.length?'_第'+(current.segment+1)+'批_共'+Math.ceil(current.matched/current.batch_size)+'批':''
     exportCsv(rows,invoices,range.start,range.end,current.invoice_groups,batch,current.filenames)
   }catch(e){fail(e.message)}
   finally{wait(false)}
 }
 async function save(action,collect){
   if(!edit||busy)return
   fail('');say('')
   try{
     const body=collect()
     wait(true)
     const review=data.dual&&['receivable','receipt_return'].includes(action)
     const result=await post(path,{action,version:data.version,...(view==='line'&&action!=='invoice_total'?{line_id:line.line_id}:{}),
       ...body,...(review?{submit_for_review:true}:{})})
     if(review&&result?.pending_approval){
       say('财务审批 #'+result.pending_approval+(result.duplicate?' 已在等待复核。':' 已送审。')+'请由另一位财务或管理员在财务审批中核准，当前余额尚未改变。')
       retry();return
     }
     if(!result?.ok)throw Error('保存结果未知，请刷新后核对。')
     window.dispatchEvent(new Event('invoice-changed'))
     if(action==='line'){
       priceInput.current=null
       if(thenIncoming)sub('incoming')
     }
     if(action==='invoice_batch'){
       const current=await api(url)
       const ids=new Set(current.rows.filter(r=>r.invoice&&!r.invoice.issued&&!r.hold).map(r=>r.source.line_id))
       if(current.version!==result.version||result.count!==body.entries.length||body.entries.some(e=>!ids.has(e.line_id))){
         retry()
         throw Error('已提交，请刷新核对批次状态，避免重复申请。')
       }
       setReceipt({base:loaded,current})
       say('已回查 '+result.count+' 行开票申请，可导出待开票 Excel 交财务。尚未实际开票。')
       return
     }
     if(action==='invoice_kind'){
       const current=await api(url)
       const saved=current.rows?.find(r=>r.source.line_id===body.line_id)
       if(!current.rights.finance||current.version!==result.version||!saved||saved.hold||saved.invoice_kind!==body.kind){
         throw Error('订单或票种已变化，请核对最新销售对账单。')
       }
       setReceipt({base:loaded,current})
       return
     }
     if(['receivable','receipt_return','after','adjustment_submit','adjustment_decide','invoice_correct','invoice_review','recheck'].includes(action))window.dispatchEvent(new Event('hexu:receivables'))
     say(({distribution_rebind:'已复核分销关系，原价和进项凭证未变。请重新选择开票需求及抬头。',source_supplier_mapping:'供货方映射已保存在本地 ERP，未回写吉客云。',source_cost_override:'成本修正已保存在本地 ERP，未回写吉客云。',invoice_need:'开票需求已保存，未提交申请。',incoming_draft:'进项草稿已保存。可关闭窗口，价格齐了再继续核价。',incoming_draft_clear:'进项草稿已清除。',incoming_invoice:'进项票已保存，未提交下游开票。请按票号核对整票金额。',contract_price:'已保存合同价格及上下游依据。',cost_rule:'成本规则已保存。',remove_cost_rule:'已停用成本规则，历史核价不变。',alias_review:'四方品名已保存，已带入本行开票核对。',alias_remove:'映射已解除，已保留原单。',attribution:'已保存销售归属。',group_submit:'已提交归团，待独立复核。',group_decide:body.decision==='approved'?'已归团，未生成重复订单。':'已驳回归团申请。',group_release:'已解除人工归团，请核对当前排期。',
       return_submit:'已登记回库凭据，待独立复核。',return_decide:body.decision==='approved'?'已核准回库凭据，未改变库存。':'已驳回回库凭据。',
       adjustment_submit:'跨期调整已提交，等待另一位财务或管理员核准。',adjustment_decide:body.decision==='approved'?'已核准当期调整，请查看发票与应收处理进度。':'已驳回申请，原单保持不变。',receipt_return:'已登记凭证退回，请核实剩余超收或确认调整余额。',invoice_correct:'已登记更正凭证，原票已留存，请核对销项和应收。',invoice_review:'已复核原票。',invoice_withdraw:'旧申请已撤回并留档，未调用外部开票。',invoice_handoff:'已记录财务交接，尚未确认实票。',retail:'统一零售价已保存，仅 ERP 生效，未同步吉客云。',receivable:'已更新应收池，销售可按单认领。',invoice_total:'已确认整票金额。',invoice_issued:'下游实票已登记，请查看三方核对结果。',recheck:'复核已登记，今日可纳入对账。',rule:'价格已保存',rate:'费率已保存',line:'已保存核价',after:'售后工单已保存',title:'抬头已保存',invoice:data.line?.invoice_request?.status==='pending'?'审核通过，已进入待开票清单。':'财务已确认，已进入待开票清单，尚未实际开票。'})[action])
     retry()
   }catch(e){
     fail(e.message)
     if(action==='invoice_kind')retry()
   }
   finally{wait(false)}
 }
 const destinations=[
   ...(canReadSource?[['source','查销售单']]:[]),
   ...(finance?[['pool','开票池']]:[]),
   ...(finance&&canWrite?[['bulk','批量开票'],['batch','批量核价']]:[]),
   ...(staff&&!limited?[['report',finance?'对账与开票':'销售对账']]:[]),
   ...(line?[['line','选择的商品行']]:[]),
   ...(!limited&&canIntake(session)?[['wechat','微信收单']]:[]),
   ...(staff&&!limited?[['adjustments','跨期调整'],['rules','定价与费率']]:[]),
   ...(finance?[['platform_fees','平台手续费'],['retail','统一售价']]:[])
 ]
 const mainViews=['source','pool','bulk','report']
 const extras=destinations.filter(([key])=>view==='line'?key!=='line'&&key!==previousView:!mainViews.includes(key)&&key!==view)
 const back=destinations.find(([key])=>key===previousView)
 function canLeave(){
   if(busy||!leaveExport()||edits.panel.current?.querySelector('[data-bank-check="busy"],.sb-panel[disabled],.ip-pool[disabled],.platform-fees fieldset[disabled],.order-notes textarea:disabled'))return false
   if(edits.panel.current?.querySelector('[data-bank-check="draft"]')&&!window.confirm('银行流水还未核对，离开后需要重新导入。确定离开吗？'))return false
   // The incoming invoice form already confirms its own changes.
   if(view==='line'&&mappingGuard.current)return mayLeave()
   if(!mayLeave())return false
   const priceDraft=priceInput.current&&priceInput.current.key===priceDraftKey(data)
   return !canWrite||(!priceDraft&&!edits.changed())||window.confirm('销售资料尚未保存，确定放弃本次编辑并离开吗？')
 }
 // In the main workspace back() runs the route guard, including browser Back.
 const leave=()=>{if(workspace||canLeave())close()}
 return <Drawer title={view==='line'?costing?'校准维护':'销售与售后':view==='rules'?'价目表与费率':view==='batch'?'批量核价':view==='bulk'?'批量开票':limited?'销售单':!canWrite?'查销售单与试算':finance?'销售核对与开票':'销售核对与售后'} subtitle={view==='bulk'?'选择已审核的申请，生成税局导入表':'吉客云原单只读 · ERP 单独记录业务处理'} className={'sales-desk'+(view==='line'&&costing?' ca-detail':'')+(['report','pool','bulk','wechat','platform_fees'].includes(view)?' sd-report':'')} canLeave={canLeave} onClose={leave}>
  <div className="stack" {...edits.events}>
   <div className="desk-navigation" key={view}>
    {view==='line'?
     <><Button kind="link" disabled={busy} onClick={()=>back?jump(back[0]):leave()}>← 返回{back?back[1]:'订单列表'}</Button>
       {localCalibration&&back?.[0]==='batch'&&nextBatchRow&&<Button kind="soft" disabled={busy} onClick={()=>{if(canLeave())choose(nextBatchRow,'price')}}>下一条{batchExceptions?'异常':''}</Button>}</>:
     <Tabs label="销售工作台" value={view} options={destinations.filter(([key])=>mainViews.includes(key)||key===view)}
      onChange={key=>{if(!busy)jump(key)}}/>}
    {extras.length>0&&<details onKeyDown={e=>{
      if(e.key==='Escape'&&e.currentTarget.open){
       e.preventDefault();e.stopPropagation();e.currentTarget.open=false;e.currentTarget.querySelector('summary').focus()
      }
    }}><summary>更多工具</summary>
     <div className="row">{extras.map(([key,label])=><Button key={key} disabled={busy} onClick={()=>jump(key)}>{label}</Button>)}</div>
    </details>}
   </div>
   {!limited&&!canWrite&&<p className="sd-hint">当前账号可查销售单、试算毛利。请使用个人运营或编辑账号登记售后，财务或管理员账号核价、选票和确认应收。</p>}
   {problem&&<div role="alert" className="sd-error">{problem} <Button kind="link" onClick={()=>{fail('');retry()}}>重试</Button></div>}
   {notice&&<p role="status" className="sd-hint">{notice}</p>}
   {view==='line'&&staff&&row&&data.rights.edit&&<OrderNotes key={row.line_id} row={row} canWrite={canWrite} expanded={initial==='notes'}/> }
   {view==='line'&&data?.line&&finance&&data.rights.finance&&!costing&&<div>
    {section==='invoice'&&!['pool','bulk'].includes(previousView)&&<Button onClick={()=>jump('pool')} disabled={busy}>返回开票池</Button>}
    <Button kind="soft" onClick={statementForOrder} disabled={busy}>本单对账与票种</Button>
    {onCollection&&data.line.receivable&&section!=='receivable'&&<Button onClick={()=>onCollection(data.line.client,data.line.receivable.bill)}>在应收池查看</Button>}
   </div>}
   {(view==='report'||view==='adjustments')&&<>
    <p className="sub">{view==='report'?'已关账订单按原月净额显示，跨期售后另列。收款与应收状态按当前进度显示。':'仅核对已关账订单的后续调整。不会改动历史销售、发送退款或向税务平台开票。'}</p>
    <form className="sd-grid" onSubmit={e=>{e.preventDefault();protectReport(false);changeBatch(0);if(form===range&&!segment)retry();rangeSet(form)}}>
     {f('start',view==='report'?'下单开始日':'调整开始日',{type:'date',required:true})}{f('end',view==='report'?'下单结束日':'调整结束日',{type:'date',required:true})}
     {f('q','关键词',{placeholder:'客户、品牌、SKU 或两单号空格分隔'})}
     <div><Button type="submit" kind="primary" disabled={busy||form.start>form.end}>核对期间</Button></div>
    </form>
    {form.start>form.end&&<p role="alert">开始日不能晚于结束日。</p>}
   </>}
   {view==='platform_fees'&&finance?<PlatformFees session={session} canWrite={canWrite}/>:view==='wechat'&&canIntake(session)?<WechatIntake session={session} lookup={q=>{search({q,offset:0});jump('source')}}/>:['bulk','pool'].includes(view)&&finance?<>
     {view==='pool'&&canWrite&&<NameReview guard={mappingGuard}/>}
     <InvoicePool bulk={view==='bulk'} onBulk={()=>jump('bulk')} session={session} edit={canWrite&&finance} choose={choose} range={poolRange} setRange={setPoolRange}/>
    </>:
    loading?<p role="status">正在读取…</p>:error||!data?<div role="alert">{error||'无法读取销售记录'} <Button onClick={retry}>重试</Button></div>:
   <fieldset className="stack sd-stage" disabled={busy} key={auto?url:url+'-'+data.version}
      onChangeCapture={e=>{if(view==='report'&&e.target.type!=='radio')protectReport(true)}}>
    {view==='batch'&&data.rights.finance&&<SalesBatch exceptions={localCalibration&&batchExceptions} setExceptions={localCalibration?setBatchExceptions:undefined}
     nextFromBatch={localCalibration?(rows,selected)=>{if(choose(selected,'price'))setBatchRows(rows)}:undefined} onPause={pauseBatch} reloadBatch={reloadBatch} {...{data,edit,filters,search,choose,retry}} pricing={()=>jump('rules')} report={day=>{
      if(day){
        const query={start:day.slice(0,8)+'01',end:day.slice(0,7)===session.today.slice(0,7)?session.today:new Date(Date.UTC(+day.slice(0,4),+day.slice(5,7),0)).toISOString().slice(0,10),q:''}
        set(query);rangeSet(query);changeBatch(0)
      }
      jump('report')
    }}/>}
    {view==='source'&&<Source {...{data,filters,search,choose,session}}/>}
    {view==='retail'&&data.rights.finance&&<SkuPrice onPause={pauseRetail} {...{data,save,edit,session,retry}} query={retail} search={setRetail}/>}
    {view==='rules'&&data.rights.edit&&<Pricing {...{data,edit,save,row:line,choose:()=>jump('line')}}/>}
    {view==='report'&&<ProofQueue queue={data.proof_queue} choose={choose}/>}
    {view==='report'&&range===form&&edit&&finance&&data.rights.finance&&hasModule(session,'collection')&&
       <BankReconcile key={data.version+'-'+data.page_check} range={range} data={data} choose={choose} onCollection={onCollection} expanded={bank}/>}
    {view==='report'&&range===form&&<Report {...{range,data,busy,choose,edit,download,save,onCollection,changeBatch}} fromSource={()=>jump('source')}/>}
    {view==='adjustments'&&range===form&&<AdjustmentList {...{data,choose,changeBatch}}/>}
    {(view==='report'||view==='adjustments')&&range!==form&&<p>条件已变更，请重新核对期间。</p>}
    {view==='line'&&(!row?<p role="alert">此行已超出快照，或当前账号没有读取权限。请重新选择订单。</p>:<>
      <section className="sd-section ca-summary">
       <div className="between"><h3>{row.gift===1&&<Tag>赠品</Tag>}{data.display?.name||row.goods_name||'商品名缺失'} · {row.qty} {source.unit||'件'}</h3><Tag>{label(source)}</Tag></div>
       <div className="sd-refs"><span>订单编号　<b>{row.order_no}</b></span>
        {source.web_order_no&&<span>网店订单号　<b>{source.web_order_no}</b></span>}
        {row.ordered_at&&<span>{row.ordered_at}</span>}</div>
       <DistributionTerms terms={data.distribution}/>
       <OriginalGoodsMeta row={{...source,sku:row.sku}} archive={!limited&&<ArchiveLink order={row.order_no} party={data.line?.client} invoice={data.line?.invoice?.in_no}/>}/>
       <ProductSource row={source} showWarehouse={false} showCategory/>
       <OrderDisplayBrand row={source} compact/>
       <OrderLogistics row={source} session={session}/>
       {order?.receiptReview&&session.role==='admin'&&session.username==='localadmin'&&data.rights.finance&&
        session.localContext==='acceptance'&&!session.full_suite&&!session.financeRehearsal&&
        ['line_id','order_no','web_order_no','sku','spec','qty'].every(k=>source[k]===order[k])&&
        <section className="lop-explain" aria-label={order.receiptReview.transit?'在途报价差异':'采购入库核对'}>
         <b>{order.receiptReview.transit?'在途报价差异':'采购入库核对'}</b>
         {order.receiptReview.transit&&order.receiptReview.price&&<p>
          原单单价 {money(order.receiptReview.price.sale)} · 客户报价 {money(order.receiptReview.price.offer)}，请确认含税口径。仅供核对。
         </p>}
         {receiptSamples&&order.receiptReview.movement?<p>出入库明细账 · {order.receiptReview.movement.platform} ·
          含税单价 {money(order.receiptReview.movement.taxed)} / {order.receiptReview.movement.unit} ·
          入库金额 {money(order.receiptReview.movement.amount)}。成本来源「未计算」，请补核定凭证后再核价。
          <small>本机抽查于 {order.receiptReview.at}</small></p>:<p>{order.receiptReview.reason}</p>}
        </section>}
       {source.platform_after&&<section className="lop-explain" aria-label="平台售后">
         {session.role==='admin'&&order?.screenAt&&order.line_id===source.line_id&&order.order_no===source.order_no&&
          <p className="sub">网页初筛 · {order.reason}（{order.screenAt}）。仅作排查，尚未按此记录冲减。</p>}
         <b>{{not_connected:'平台整单核验凭据未同步',not_verified:'该单平台售后覆盖待核对',checked:'该平台订单已核查',needs_review:'平台售后待核对',closed_without_refund:'平台售后已关闭（未退款）'}[source.platform_after.state]}</b>
         {source.platform_after.cases.map(c=><div className="sub" key={c.case_id}>
           {c.case_id} · {c.status}{Number.isSafeInteger(c.refund)?' · 平台报告金额 '+money(c.refund):' · 金额未提供'}
         </div>)}
         {source.platform_invoice_hold&&<p className="sub">{source.platform_after.state==='not_connected'?'核实平台订单退款净额后，才能申请或交接开票。':source.platform_invoice_hold}</p>}
       </section>}
       {!(shownSection==='price'&&finance&&data.suggestion)&&<ReviewIssues issues={data.review_issues}/>}
       <details className="sd-original os-original" open={!!data.variance_issues?.length||undefined}>
        <summary>吉客云原单{Number.isSafeInteger(row.sale_cents)&&' · 商品销售金额 '+money(row.sale_cents)}</summary>
        <SourceFacts row={source} promoGiftNote={data.promo_gift_note} shown={{goodsType:source.goods_type,category:source.category,
          brand:source.display_brand||source.source_brand,comboName:source.combo_name,
          comboCode:source.combo_name?null:source.combo_sku,name:data.display?.name||row.goods_name,
          sku:row.sku,spec:source.spec,unit:source.unit}}/>
        {(Number.isSafeInteger(row.allocated_cents)||Number.isSafeInteger(row.amount_cents))&&<dl className="os-facts os-money" aria-label="原单其他金额">
          {Number.isSafeInteger(row.allocated_cents)&&<div><dt>分摊后金额</dt><dd>{money(row.allocated_cents)}</dd></div>}
          {Number.isSafeInteger(row.amount_cents)&&<div><dt>终端金额</dt><dd>{money(row.amount_cents)}</dd></div>}
        </dl>}
        <p className="sub">{(source===data.live?.row?data.live.observed_at:data.line?.observed_at)&&<>吉客云快照 {source===data.live?.row?data.live.observed_at:data.line?.observed_at} · </>}三种金额口径不同，不能相加。</p>
       </details>
       {data.line?.hold&&<p role="alert" className="sd-error">{data.line.hold}。暂不汇总、导出、处理售后或申请开票。</p>}
       {!limited&&['sale','after'].includes(section)&&<><GroupMatch match={data.line?.group_match}/>
       <GroupEvidence {...{data,save,edit}}/></>}
       {data.line?.closed&&<p>原月已关账，历史销售不改动。后续售后须在当期申请调整。</p>}
       {data.line?.reviewed_today&&<p className="sd-hint">已按原单凭据复核，今日可纳入汇总和导出。</p>}
       {data.rights.finance&&data.line?.last_check&&<details><summary>最近复核 · {data.line.last_check.day}</summary>
        <p>经办人 {data.line.last_check.actor} · 凭据 {data.line.last_check.evidence}</p></details>}
      </section>
      {(finance||limited)&&data.rights.edit&&<SalesHandoff {...{data,row,finance,canWrite,busy}} sales={limited}
        canCollect={!!onCollection} run={openHandoff} refresh={retry}/>}
      {(edit||limited)&&<div className="sd-sections"><Tabs label="商品行业务" value={shownSection} onChange={switchSection} options={tabs}/>
        {!limited&&<Button kind="soft" onClick={()=>switchSection(costing?'sale':'price')}>{costing?'销售与售后':'核价与进项'}</Button>}
      </div>}
      {data.line&&data.distribution_hold&&finance&&data.rights.finance&&['incoming','aliases','invoice','receivable'].includes(section)&&
        <div role="status" className="sd-hint between">
          <span>分销关系待核 · 请核对客户、结算主体和协议价</span>
          <Button kind="soft" onClick={()=>switchSection('price')}>{data.distribution_rebind?'复核分销关系':'查看核价'}</Button>
        </div>}
      <div className="sd-handoff-target" ref={handoffFocus} tabIndex={-1} aria-label="本单处理区域"/>
      {shownSection==='price'&&finance&&data.rights.finance&&<SourceCalibration key={row.line_id+'-'+data.version} {...{data,edit,save}}/>}
      {['incoming','aliases'].includes(section)&&finance&&<ProductInfo {...{data,row}}/>}
      {!limited&&['sale','after'].includes(section)&&<ReturnEvidence {...{data,save,edit}} today={session.today}/>}
      {edit&&finance&&data.rights.finance&&data.line?.hold&&data.line.reviewable&&<Recheck line={data.line} today={session.today} save={save}/>}
      {limited?(
        section==='invoice'?<SalesApplication {...{row,save,edit}} invoiceToken={data.live?.invoice_token} version={data.version} refresh={retry}
          submitted={()=>{fail('');say('开票申请已提交，等待财务审核。');retry()}}/>:
        section==='receivable'?<div className="sd-hint between">
          <span>{data.line?.receivable_confirmed?'财务已确认应收':'尚未确认应收 · 由财务办理'}</span>
          {hasModule(session,'collection')&&onCollection&&data.line?.receivable_confirmed&&data.line.receivable_bill&&
           <Button kind="soft" onClick={()=>onCollection(data.line.client,data.line.receivable_bill)}>本人应收跟进</Button>}
        </div>:
        section==='after'&&hasModule(session,'after')?data.line&&!data.line.hold&&!data.line.closed&&edit?
          <After limited line={data.line} save={save} today={session.today}/>:<p className="sub">{data.line?'当前单据无法新增售后，请联系财务。':'核价后可登记售后工单。'}</p>:
        <SaleSummary {...{data,row}}/>
      ):section==='sale'&&edit?<SaleSummary {...{data,row}}/>:(!edit||data.line?.hold||data.line?.closed)&&data.line?<section className="sd-section">
        <h3>{data.line.client} · {data.line.brand} · {data.line.platform}</h3>
        {costing&&<><p>核对 SKU {data.line.sku} · {data.line.price_source}</p>
        {finance&&data.rights.finance&&<><p>业务类型 {data.line.business_type||'未填'} · 行运费 {amount(data.line.freight)} · 包装 {amount(data.line.packing)} · 其他 {amount(data.line.other)}</p>
          <SavedCheck line={data.line} detail/></>}
        <p>{finance&&data.rights.finance&&<>供货参考价 {amount(data.line.supply)} · </>}销售价 {amount(data.line.sale)}</p>
        <p>已退 {money(data.totals.refund)} · 净额 {money(data.totals.net)} · 手续费 {amount(data.totals.fee)}</p></>}
        {section==='after'&&data.line.tickets.map((t,i)=><p key={i}>{t.day} · {t.kind} · {t.state} · {money(t.refund)} · {t.note}{t.reference&&' · 凭据 '+t.reference}</p>)}
        {section==='after'&&data.line.closed&&<>
          <AdjustmentHistory {...{data,save,edit}}/>
          {data.follow_up&&<p className="sd-error">{data.follow_up}</p>}
          {edit&&!data.line.hold&&!data.pending_adjustment&&!data.follow_up&&
            <After line={data.line} save={save} today={session.today}/>}
        </>}
        {finance&&data.rights.finance&&<>
          {section==='aliases'&&<FourNames line={data.line} options={data.alias_options} edit={false}/>}
          {section==='incoming'&&
            <IncomingInvoice {...{data,save,value,edit}}/>}
          {section==='invoice'&&!data.line.invoice&&!data.line.invoice_history?.length&&data.line.closed&&<p>该订单已关账，无开票记录。</p>}
          {section==='invoice'&&(!data.line.closed||data.line.invoice||data.line.invoice_history?.length>0)&&
            <Invoice {...{data,row,save}} readOnly={!edit||!data.invoice_follow_up||!!data.line.hold}/>}
          {['invoice','incoming'].includes(section)&&data.line.closed&&data.invoice_groups?.length>0&&
            <InvoiceTotals groups={data.invoice_groups.filter(g=>g.side!=='in'||(!data.line.incoming_invoice&&section!=='incoming'))} save={save} edit={edit&&!data.line.hold&&!data.pending_adjustment} value={value}/>}
          {section==='receivable'&&(!data.adjusted||!data.line.receivable||data.line.hold||data.pending_adjustment)&&<p>{data.line.receivable?'已确认应收 · '+data.line.receivable.bill:'尚未确认应收'}</p>}
          {section==='receivable'&&edit&&data.adjusted&&!data.line.hold&&!data.pending_adjustment&&data.line.receivable&&
            <Receivable key={data.version} {...{data,save,value}} today={session.today} open={onCollection}/>}
        </>}
      </section>:!edit?<Preview row={row} checks={data.checks}/>:<>
       {shownSection==='price'&&!data.line&&finance&&data.rights.finance&&!data.draft_lock&&(thenIncoming||!data.suggestion)&&
        <div className="sd-hint">{thenIncoming?'保存核价后会回到进项登记，仍需核对实票。':'价格没到齐？可以先录上游票，客户的开票需求也可在订单列表先选。'}
          <Button kind="link" onClick={()=>switchSection('incoming')}>{data.incoming_draft?'查看草稿':'先录进项'}</Button>
        </div>}
       {shownSection==='price'?<><Line {...{data,row,save,thenIncoming,priceInput,pricing:()=>jump('rules')}}/>
        {data.line&&finance&&data.rights.finance&&<SalesAttribution key={data.version} {...{data,edit,save,busy}}/>}</>:
       section==='incoming'&&finance&&data.rights.finance?<IncomingInvoice {...{data,save,value,edit}}
         guard={mappingGuard} onPrice={()=>switchSection('priceIncoming')} openNames={()=>{say('');fail('');sub('aliases')}}/>:
       section==='aliases'&&data.line&&finance&&data.rights.finance?<section className="sd-section">
        <FourNames key={data.version} line={data.line} options={data.alias_options} save={save} edit={edit&&!data.line.invoice&&!data.distribution_hold} draftInvoice={data.incoming_draft}/>
        <div className="row"><Button onClick={()=>switchSection('incoming')}>查看进项票</Button>
        {data.line.invoice_need!=='none'&&<Button kind="soft" onClick={()=>switchSection('invoice')}>去财务开票</Button>}</div>
       </section>:
       !data.line?<div className="sd-hint">先保存核价，才能按本行金额办理{section==='invoice'?'财务开票':section==='receivable'?'应收确认':'售后'}。
         <Button kind="link" onClick={()=>switchSection('price')}>去核价</Button>
         {finance&&data.rights.finance&&!data.draft_lock&&<Button kind="link" onClick={()=>switchSection('incoming')}>{data.incoming_draft?'查看草稿':'先录进项'}</Button>}
       </div>:
       section==='receivable'&&finance&&data.rights.finance?<Receivable key={data.version} {...{data,save,value}} today={session.today} open={onCollection}/>:
       section==='after'?<After line={data.line} save={save} today={session.today}/>:<Invoice {...{data,row,save}} openNames={()=>switchSection('aliases')} openIncoming={()=>switchSection('incoming')}/>}
      </>}
    </>)}
   </fieldset>}
  </div>
 </Drawer>
}
