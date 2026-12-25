import React,{useState} from 'react'
import {Button} from './ui.jsx'
import {mappingSuggestions} from './nameReview.js'
import './fourNames.css'

const label=p=>[p.name,p.spec,p.owner,p.code,p.barcode,p.sku].filter(Boolean).join(' · ')
const same=m=>new Set([m.incoming,m.product.name,m.ledger,m.outgoing]).size===1
export function NameSummary({mapping:m}){
 if(!m)return null
 return <div className={'four-badge '+(same(m)?'same':'')} title={label(m.product)}>
  <strong>{same(m)?'四方一致':'异名已审核'}</strong>
  <span>进项　{m.incoming}</span><span>库存　{m.product.name} · {m.product.spec}</span>
  <span>台账　{m.ledger}</span><span>销项　{m.outgoing}</span>
 </div>
}

export default function FourNames({line,options,save,edit,draftInvoice}){
 const current=line.invoice?.name_map||line.name_map
 const {products=[],templates=[],exact=[],suggested=[],error}=options||{}
 const original=line.source.goods_name
 const incoming=line.incoming_invoice
 const evidence=incoming||(!current&&draftInvoice)
 const compatible=evidence?templates.filter(t=>t.incoming===evidence.incoming&&t.supplier===evidence.supplier):templates
 const initial=current||(compatible.length===1?compatible[0]:null)
 const suggestedNames=mappingSuggestions(options,exact.length===1?exact[0]:'')
 const preset=!initial&&!evidence&&suggestedNames.length===1?suggestedNames[0]:null
 const [draft,set]=useState({supplier:evidence?.supplier||initial?.supplier||preset?.supplier||'',incoming:evidence?.incoming||initial?.incoming||preset?.incoming||'',
    ledger:initial?.ledger||original,outgoing:initial?.outgoing||original,reason:'',
    sku:initial?.product.sku||(exact.length===1?exact[0]:'')})
 const [q,search]=useState(''),[ok,confirm]=useState(false),[remove,clear]=useState(false)
 const change=patch=>{set(old=>({...old,...patch}));confirm(false);clear(false)}
 const product=products.find(p=>p.sku===draft.sku)
 const matches=products.filter(p=>(!exact.length||exact.includes(p.sku))&&label(p).toLowerCase().includes(q.trim().toLowerCase()))
 const previous=incoming?[]:mappingSuggestions(options,draft.sku)
 const field=(key,title,placeholder)=><label>{title}<input readOnly={!!incoming&&['supplier','incoming'].includes(key)} value={draft[key]} maxLength={120} placeholder={placeholder}
    onChange={e=>change({[key]:e.target.value})}/></label>
 const ready=ok&&!!product&&Object.values(draft).every(v=>v.trim())
 const stale=current&&options&&!products.some(p=>Object.keys(current.product).every(k=>p[k]===current.product[k]))
 const apply=()=>{const {sku,...values}=draft;save('alias_review',()=>({...values,product,confirmed:true}))}
 return <section className="four-names">
  <div className="between"><strong>四方品名映射</strong><small>{line.client} · {line.sku}</small></div>
  <NameSummary mapping={current}/>
  {current&&<small>{current.supplier} · {current.actor} 于 {current.day} 核对 · {current.reason}</small>}
  {stale&&<p role="alert">原库存资料已变化或暂不可用，请重新核对。</p>}
  {incoming&&<small>供方和进项品名取自已登记的进项发票。「进项与品名」可查看原票和核对依据。{!current&&'未设置映射时，台账和销项沿用销售单原名。'}</small>}
  {!current&&!incoming&&<small>原单「{original}」保留不变。四方同名可直接核票，品名有差异请先审核。</small>}
  {edit&&options&&<details open={!current||!!stale}>
   <summary>{current?'修改或解除映射':compatible.length?'有历史映射待确认':'核对四方品名'}</summary>
   {options.conflict?<p role="alert">{options.conflict}</p>:options.issue&&!current&&<p role="alert">{options.issue}，请复核原单及库存。</p>}
   {!current&&!incoming&&draftInvoice&&<small>供方与品名来自进项草稿，请对照原票确认。</small>}
   {product&&options.via&&product.sku===exact[0]&&<small>已按 {options.via} 对应吉客云库存，条码 {product.barcode||'未提供'}。</small>}
   {!error&&!options.issue&&!product&&<p role="alert">{exact.length>1?'同一货号有多个库存规格，请选择对应货主和规格。':'未唯一匹配库存，请人工选择商品并核对规格。'}</p>}
   {error&&<p role="alert">{error}</p>}
   {preset&&draft.supplier===preset.supplier&&draft.incoming===preset.incoming&&<small>已按库存规格预填已审映射「{preset.supplier} · {preset.incoming}」，请对照实票确认。</small>}
   {compatible.length>0&&<label>同客户、品牌及 SKU 的历史方案
    <select value="" onChange={e=>{if(e.target.value){const t=compatible.find(v=>String(v.id)===e.target.value)
       change({supplier:t.supplier,incoming:t.incoming,ledger:t.ledger,outgoing:t.outgoing,sku:t.product.sku,reason:''});search('')}}}>
     <option value="">{compatible.length===1?'已预填，请确认供应商与实票':'请选择供应商和进项品名'}</option>
     {compatible.map(t=><option key={t.id} value={t.id}>{t.supplier} · {t.incoming} → {t.outgoing}</option>)}
    </select></label>}
   <div className="four-grid">
    <label>吉客云库存 · {exact.length?'货号命中 '+exact.length+' 个规格':'请核对推荐结果'}
     <input type="search" value={q} onChange={e=>search(e.target.value)} placeholder="查库存名称、规格、条码或货主"/>
     <select value={draft.sku} aria-label="选择吉客云库存" onChange={e=>change({sku:e.target.value,...(!incoming?{supplier:'',incoming:'',reason:''}:{})})}>
      <option value="">选择库存商品与规格</option>
      {[...new Set([product,...matches.slice(0,100)].filter(Boolean))].map(p=><option key={p.sku} value={p.sku}>{suggested.includes(p.sku)?'推荐 · ':''}{label(p)}</option>)}
     </select>
     <small>{product?label(product):'未选择库存规格'}{matches.length>100?' · 仅列前 100 项，请搜索缩小范围':''}</small>
    </label>
    <div>{field('supplier','上游供应商','按进项票填写供货方')}
     {!!previous.length&&<select aria-label="使用上传表格的已审品名" value="" onChange={e=>{if(e.target.value!==''){const t=previous[+e.target.value];change({supplier:t.supplier,incoming:t.incoming})}}}>
      <option value="">从已审核的 Excel 映射选取</option>
      {previous.map((t,i)=><option key={i} value={i}>{t.supplier} · {t.incoming}</option>)}
     </select>}
     {field('incoming','上游进项票品名','照录实际票面')}</div>
    {field('ledger','内部台账品名','内部核算使用的名称')}
    {field('outgoing','下游销项票品名','将带入财务开票 Excel')}
   </div>
   {field('reason','核对依据','例如合同明细、条码、规格与进项票对应关系')}
   <label className="four-confirm"><input type="checkbox" checked={ok} onChange={e=>confirm(e.target.checked)}/>已核对供应商、客户、商品和规格，确认四个名称对应同一商品</label>
   <Button kind="primary" disabled={!ready} onClick={apply}>{line.invoice_need==='none'?'确认四方映射':'确认映射并带入开票'}</Button>
   <small>{incoming?'已登记的进项票保留原品名和金额。':'请先保存映射，再填票号与金额。'}下次同一客户及商品可复用，仍需人工确认。</small>
   {current&&<div><label className="four-confirm"><input type="checkbox" checked={remove} onChange={e=>clear(e.target.checked)}/>解除本行并停用该版本的推荐，保留其他已审单据</label>
    <Button disabled={!remove} onClick={()=>save('alias_remove',()=>({confirmed:true}))}>解除映射</Button></div>}
  </details>}
 </section>
}
