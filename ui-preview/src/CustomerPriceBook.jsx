import React,{useMemo,useState} from 'react'
import {Button,Drawer,Tabs,Tag,WorkspaceContext,money,number} from './ui.jsx'
import {post,useRead} from './liveApi.js'
import {dates} from './liveReporting.js'
import './customerPriceBook.css'

const path='/api/local-price-book'
const size=12
const name=g=>[g.client_name,g.client].filter(Boolean).join(' · ')
const info=g=>[g.sku,g.spec,g.unit,g.channel].filter(Boolean).join(' · ')
const label=(n,unit='行')=>number(n)+' '+unit

function Confirm({item:g,from,to,close,saved,busy,setBusy}){
 const revoke=!!g.revision
 const [starts,start]=useState(g.starts),[ends,end]=useState(g.ends)
 const [reason,explain]=useState(''),[confirmed,check]=useState(false),[error,fail]=useState('')
 const invalid=!confirmed||!reason.trim()||!starts||!ends||starts>g.starts||ends<g.ends
 async function submit(e){
   e.preventDefault()
   if(invalid||busy)return
   fail('');setBusy(true)
   try{
     const action=revoke?{action:'revoke',revision:g.revision}:{from,to,starts,ends,token:g.token}
     const result=await post(path,{...action,evidence:reason.trim(),confirmed:true})
     if(!result?.ok)throw Error('档案未保存，请重新核对')
     saved(revoke?'已撤销，已核价的订单保持不变。':'已建立价格档案，重新核对 '+label(result.lines)+'。尚未提交财务。')
   }catch(ex){fail(ex.message||'保存失败，请重新选择价格')}finally{setBusy(false)}
 }
 return <form className="cpb-editor" onSubmit={submit}>
   <Button kind="link" disabled={busy} onClick={close}>‹ 返回列表</Button>
   <h3>{revoke?'撤销价格档案':'确认客户约定价'}</h3>
   <div><strong>{name(g)}</strong><p>{g.name} · {money(g.sale)} / {g.unit}</p><small>{info(g)}</small></div>
   {revoke?<p>{g.starts} 至 {g.ends} · {g.evidence}</p>:<>
     <p>已归集 {label(g.lines)}同价订单明细。请按合同或生效报价确定有效期，不能只凭成交价建档。</p>
     <div className="cpb-range">
       <label>生效日期<input required type="date" min={from} max={g.starts} value={starts} onChange={e=>{start(e.target.value);check(false)}}/></label>
       <label>到期日期<input required type="date" min={g.ends} value={ends} onChange={e=>{end(e.target.value);check(false)}}/></label>
     </div>
   </>}
   <label>{revoke?'撤销原因':'定价依据'}<input required maxLength={180} placeholder={revoke?'填写撤销原因':'合同编号或已生效报价单号'} value={reason} onChange={e=>{explain(e.target.value);check(false)}}/></label>
   <label className="cpb-agree"><input type="checkbox" checked={confirmed} onChange={e=>check(e.target.checked)}/>{revoke?'确认停止后续引用，保留历史记录':'已核对客户、渠道、商品规格、单价及有效期'}</label>
   {error&&<p role="alert">{error}</p>}
   <Button type="submit" kind="primary" disabled={busy||invalid}>{busy?'处理中…':revoke?'确认撤销':'确认建档'}</Button>
 </form>
}

export function Book({from,to,close,initialQuery='',source}){
 const req=useRead(path+'?'+new URLSearchParams({from,to}))
 const data=req.data
 const [choice,setTab]=useState(''),[q,search]=useState(initialQuery),[page,at]=useState(0)
 const [selected,select]=useState(null),[busy,setBusy]=useState(false),[note,say]=useState('')
 const exact=!!initialQuery&&q===initialQuery
 const {clear,flagged,records}=useMemo(()=>{
   const groups=data?.groups||[]
   // A SKU carried from an order is an identifier, never a substring of a
   // different SKU, customer name or contract. Preserve it when changing tabs.
   const scope=g=>!source||(g.client===source.client_code&&g.sku===source.sku&&
     ['spec','channel','unit','barcode'].every(k=>!source[k]||source[k]===g[k]))
   const match=g=>scope(g)&&(exact?g.sku===initialQuery:!q.trim()||
     [name(g),info(g),g.name,g.evidence,g.barcode].join(' ').toLowerCase().includes(q.trim().toLowerCase()))
   return {clear:groups.filter(g=>!g.warning&&match(g)),
     flagged:(data?.flagged_groups||groups.filter(g=>g.warning)).filter(match),
     records:[...(data?.upstream_groups||[]),...(data?.records||[])].filter(match)}
 },[data,q,exact,initialQuery,source])
 const tab=choice||(exact&&!clear.length?(flagged.length?'flagged':records.length?'records':'clear'):'clear')
 const rows=({clear,flagged,records})[tab]
 const saved=message=>{select(null);at(0);say(message);req.retry()}
 return <WorkspaceContext.Provider value={null}><Drawer title="客户价格档案" subtitle={from+' 至 '+to+' · 按下单日归集销售单价'} onClose={()=>{if(!busy)close()}} className="cpb">
   {note&&<p className="sd-hint" role="status">{note}</p>}
   {req.error?<p role="alert">无法读取价格档案。<Button onClick={req.retry}>重试</Button></p>:!data?<p role="status">正在核对原单和商品档案…</p>:
    selected?<Confirm {...{from,to,busy,setBusy,saved}} item={selected} close={()=>select(null)}/>:<>
     <div className="cpb-summary">
      <strong>{source?'本期全量 · ':''}已匹配 {label(data.matched)} <small>/ {label(data.total)}</small></strong>
       {!!data.upstream_matched&&<p>其中 {label(data.upstream_matched)} 直接引用吉客云已生效报价，见「全部档案」。</p>}
      <p>缺客户编号 {number(data.missing_customer)} · 缺商品资料 {number(data.missing_fields)} · 冲突 {number(data.conflict)} · 待核 {number(data.pending)}</p>
      <small>同客户、SKU、规格、单位和渠道按有效期复用。只提供对下售价，供货价另核。未写回吉客云。</small>
     </div>
     {source&&<p className="sub">仅查客户 {source.client_code} · {[source.goods_name,source.sku,source.spec,source.unit,source.channel].filter(Boolean).join(' · ')}</p>}
     {!source&&exact&&<p className="sub">已按原单 SKU 精确筛选。请再核对客户、规格和有效期。</p>}
     <Tabs options={[[ 'clear','可建档 '+clear.length],['flagged','交易差异 '+flagged.length],['records','全部档案 '+records.length]]} value={tab} label="客户价格分类" onChange={v=>{setTab(v);at(0);say('')}}/>
     {tab==='flagged'&&<p className="sub">这里只列能定位到具体商品的交易警告，已计入冲突，不能直接建档。</p>}
     {!source&&<input className="cpb-search" type="search" aria-label="搜索客户价格" placeholder="客户编号、商品、SKU、渠道或合同号" value={q} onChange={e=>{search(e.target.value);at(0)}}/>}
     <div className="between"><span className="sub">{tab==='records'?'含已撤销记录':number(rows.length)+' 组 · '+label(rows.reduce((a,g)=>a+g.lines,0))}</span>
      {rows.length>size&&<div className="row"><Button disabled={!page} onClick={()=>at(page-1)}>上一页</Button><small>{page+1} / {Math.ceil(rows.length/size)}</small><Button disabled={(page+1)*size>=rows.length} onClick={()=>at(page+1)}>下一页</Button></div>}</div>
     {!rows.length&&<p className="sub">{source&&!clear.length&&!flagged.length&&!records.length?'该客户和商品暂无可直接采用的报价或建档候选。请返回展开订单，核实规格、计量单位和报价有效期。':q?'未找到匹配项':tab==='records'?'还没有确认过的价格。':'该分类暂无价格组。'}</p>}
     {rows.slice(page*size,page*size+size).map(g=><article key={g.key||g.token||g.revision||JSON.stringify([g.client,g.sku,g.channel,g.unit,g.spec,g.starts])}>
      <div><strong>{name(g)}</strong><p>{g.name}</p><small>{info(g)}</small>
       <small>{g.starts} 至 {g.ends} · {label(g.lines??g.line_count)}</small>
       {g.warning&&<small className="cpb-warning">{g.warning}</small>}
       {g.evidence&&<small>依据　{[g.evidence,g.actor,g.created_at].filter(Boolean).join(' · ')}</small>}
       {g.revoked_at&&<small>撤销　{g.revoked_reason} · {g.revoked_by} · {g.revoked_at}</small>}</div>
      <div><strong>{money(g.sale)}</strong>
       {g.source==='jackyun'?<Tag>吉客云 · 只读</Tag>:g.revoked_at?<Tag>已撤销</Tag>:g.warning?<Tag tone="amber">待核对</Tag>:<Button kind={g.revision?'link':'soft'} onClick={()=>{say('');select(g)}}>{g.revision?'撤销':'核对建档'}</Button>}</div>
     </article>)}
    </>}
 </Drawer></WorkspaceContext.Provider>
}

export default function FinanceCheck({go,stale,observedAt,cutoff,end,start,openDesk,pending,rehearsal,revision}){
 const [show,open]=useState(false)
 const from=end&&[start,dates(end,30)[0]].filter(Boolean).sort().at(-1)
 const req=useRead(end&&from<=end&&!rehearsal?'/api/local-stats?'+new URLSearchParams({view:'invoice_review',from,to:end}):'',{revision})
 const r=req.data
 return <section className="panel cpb-check" aria-label="财务送审进度">
   <div><strong>{rehearsal?'财务演练':'开票前校对'}</strong>
    {rehearsal?<p>5 笔真实原单回放 · 供货价、售后和票据均为模拟资料，退出服务后清除。</p>:
     r?<p>{from} 至 {end}　完单非赠品 {label(r.eligible)} · 已核价 {number(r.checked)} · 已录进项 {number(r.receipts)} · 可新送审 {number(r.delivery?.sendable)}</p>:
     <p>{req.error?'预检报告暂不可用，请检查本机资料。':req.loading?'核对近 30 天订单…':'待取得销售快照'}</p>}
    {stale&&<p className="cpb-old">订单快照已过期 · {cutoff?'数据截至 '+cutoff:'覆盖截止待核实'}{observedAt?' · 文件生成于 '+observedAt:''}</p>}
    <small>财务待审核只统计已提交的开票申请。{pending===0?'目前没有待审申请。':Number.isSafeInteger(pending)?'当前待审核 '+label(pending)+'。':''}</small>
   </div>
   <div className="row">
     {go&&<Button kind="link" onClick={()=>go({page:'structure'})}>查看流程</Button>}
     {!rehearsal&&<Button disabled={!end||!from||from>end} onClick={()=>open(true)}>客户价格档案</Button>}
     {pending>0?<Button kind="primary" onClick={()=>openDesk('sales-desk',{initial:'pool',stage:'pending'})}>查看待审核</Button>:
       <Button kind="soft" onClick={()=>openDesk('sales-desk',{initial:'pool'})}>查看开票池</Button>}
   </div>
   {show&&<Book key={from+end} {...{from}} to={end} close={()=>open(false)}/>}
 </section>
}
