import {DistributionTerms} from './OrderSource.jsx'
import SmartSelect from './SmartSelect.jsx'
import {hasModule} from './moduleAccess.js'
import React,{useEffect,useLayoutEffect,useRef,useState} from 'react'
import {useRead,post} from './liveApi.js'
import {Button,Drawer} from './ui.jsx'
import './salesCatalog.css'
const endpoint='/api/sales-desk'
const primaryFilters=['待处理','可确认','已处理']
const detailFilters=['全部','原单与ERP价差','原单与报价价差','缺报价','客户无报价','报价待核','分销待核','同价','待确认开票','档案待核','已记录']
const focusedWidth='(max-width: 1100px)'
const invoiceOptions=['普票','专票','无需开票']
const price=n=>n==null?'未取到':'¥'+Number(n).toFixed(2)
const yuan=n=>n==null?'':(n/100).toFixed(2)
const asCents=text=>{
 if(text==='')return null
 if(!/^\d{1,7}(\.\d{1,2})?$/.test(text))throw new Error('价格须为非负数字，最多两位小数')
 const [a,b='']=text.split('.')
 return Number(a)*100+Number(b.padEnd(2,'0'))
}
function PriceOverview({item,writable,editing,toggleEdit,saveDraft,onDirty}){
 const {source_sale_unit_cents:origin,local_sale_unit_cents:local,comparison,price_unit:unit,quote,quote_unit:quoteUnit,price_review:review}=item
 const matched=!item.distribution_block&&comparison==='两边同价',diff=comparison==='两边价差'
 const delta=diff&&origin!=null&&local!=null?local-origin:null
 const tone=diff?'different':matched?'matched':'pending'
 const missing=origin==null&&local==null?'两边均缺价':origin==null?'缺吉客云原单价':local==null?'缺 ERP 销售单价':'规格或单位待核'
 const heading=item.distribution_block?'分销待核':matched?'两边同价':diff?'ERP 与原单有价差':comparison==='原单已变，需重新核价'?comparison:missing
 const quoteDelta=item.state==='价差'&&origin!=null&&item.quote_cents!=null?item.quote_cents-origin:null
 const [source,setSource]=useState(yuan(review?.operation==='draft'?review.origin_cents:origin))
 const [sales,setSales]=useState(yuan(review?.operation==='draft'?review.sales_cents:local))
 const [reason,setReason]=useState(review?.operation==='draft'?review.reason:'')
 const [busy,working]=useState(false),[error,fail]=useState('')
 function edit(){
  setSource(yuan(review?.operation==='draft'?review.origin_cents:origin))
  setSales(yuan(review?.operation==='draft'?review.sales_cents:local))
  setReason(review?.operation==='draft'?review.reason:'')
  fail('');toggleEdit()
 }
 async function save(e){
  e.preventDefault(); if(busy)return
  working(true);fail('')
  try{
   const origin_cents=asCents(source),sales_cents=asCents(sales)
   if(origin_cents==null&&sales_cents==null)throw new Error('至少填写一边建议价')
   await post(endpoint,{action:'crosscheck',operation:'draft',signature:item.signature,line_id:item.line_id,
      origin_cents,sales_cents,reason,request_id:crypto.randomUUID()})
   saveDraft({operation:'draft',origin_cents,sales_cents,reason:reason.trim()})
  }catch(e){fail(e.message)}finally{working(false)}
 }
 return <form className="sc-overview" aria-label="价格对照" onSubmit={save}>
  <div className="sc-overview-head"><h4>价格对照</h4><span className={'sc-compare-status '+tone}>{heading}</span></div>
  <dl className="sc-overview-values">
   {[
    ['吉客云原单价',origin==null?null:origin/100,unit],
    ['ERP 销售单价',local==null?null:local/100,unit],
    ['客户专属报价',quote==null?null:quote,quoteUnit]
   ].map(([label,amount,priceUnit],i)=><div key={label}><dt>{label}</dt><dd className={amount==null?'sc-price-missing':''}>
    {price(amount)}{amount!=null&&priceUnit&&<small> / {priceUnit}</small>}</dd>
    {editing&&i<2&&<label className="sc-tile-edit">建议价（元）<input aria-label={label+'建议价（元）'} value={i===0?source:sales}
      onChange={e=>{onDirty();(i===0?setSource:setSales)(e.target.value)}} inputMode="decimal" disabled={busy}/></label>}</div>)}
  </dl>
  <p className={'sc-compare-summary '+tone}>{item.distribution_block|| (delta!=null?<><strong>ERP {delta>0?'高于':'低于'}原单 {price(Math.abs(delta)/100)}</strong>{unit&&' / '+unit}</>:matched?'ERP 与吉客云原单价一致。':comparison==='原单已变，需重新核价'?'历史核价保留，但不能用于确认当前原单。':'暂不计算价差，缺价不按 0 元算。')}</p>
  {quoteDelta!=null&&<p className="sc-compare-summary different"><strong>客户报价{quoteDelta>0?'高于':'低于'}原单 {price(Math.abs(quoteDelta)/100)}</strong>{quoteUnit&&' / '+quoteUnit}</p>}
  <p className="sc-compare-note">{review?.operation==='confirm'?'同价已核 · ':review?.operation==='draft'?'调价草稿已保存，未回写 · ':''}{item.quote_source&&item.quote_source+' · '}客户专属报价不参与 ERP 同价判定。</p>
  {editing?<div className="sc-tile-save"><label>修改理由<input value={reason} onChange={e=>{onDirty();setReason(e.target.value)}} maxLength={180} required disabled={busy}/></label>
   <p className="sc-compare-note">只保存调价草稿，原单和 ERP 正式销售价不变，不回写吉客云。</p>
   {error&&<p role="alert">{error}</p>}
   <div className="row"><Button disabled={busy} onClick={toggleEdit} type="button">取消编辑</Button><Button disabled={busy||!reason.trim()} kind="primary" type="submit">保存调价草稿</Button></div>
  </div>:writable&&unit&&!matched&&<Button type="button" className="sc-edit-prices" aria-expanded={false} onClick={edit}>编辑价格</Button>}
 </form>
}
export default function SalesCatalog({initialQuery="",initialLine="",page,session,openDesk,back,go,canArchive}){
 const product=page==='my_products',admin=session.role==='admin'
 const [filter,setFilter]=useState(()=>product||initialQuery||initialLine?'全部':'待处理'),[brand,changeBrand]=useState('')
 const [selected,setSelected]=useState([]),[invoice,setInvoice]=useState([]),[choices,setChoices]=useState({}),[batchBusy,workingBatch]=useState(false)
 const [offset,skip]=useState(0),[term,input]=useState(initialQuery),[q,query]=useState(initialQuery)
 const [focus,choose]=useState(null),[value,change]=useState(''),[busy,setBusy]=useState(false),[msg,say]=useState('')
 const {data,error,retry}=useRead(endpoint+'?'+new URLSearchParams({view:page,filter,offset,q,brand,line:q===initialQuery&&offset===0?initialLine:''}),{auto:true,paused:!!focus})
 const [draft,setDraft]=useState(null),[draftDirty,setDraftDirty]=useState(false),[confirmBusy,setConfirmBusy]=useState('')
 const jumpBack=useRef(null), detailHeading=useRef(null)
 const focusId=focus?.line_id
 const position=focusId&&data?data.rows.findIndex(x=>x.line_id===focusId):-1
 const listRef=useRef(null)
 function step(delta){
  const row=data?.rows[position+delta]
  if(position<0||!row||!leave())return
  choose(row);change(row.memo);setDraft(null);setDraftDirty(false);say('')
 }
 useLayoutEffect(()=>{
  if(!focusId||product)return
  const panel=detailHeading.current?.closest('aside')
  if(panel)panel.scrollTop=0
  if(!window.matchMedia?.(focusedWidth).matches){
   listRef.current?.querySelector('.sc-item[aria-pressed=true]')?.scrollIntoView?.({block:'nearest'})
  }
 },[focusId,product])
 useLayoutEffect(()=>{
  if(product||!window.matchMedia?.(focusedWidth).matches)return
  if(focusId){
   const h=detailHeading.current
   if(h){h.focus({preventScroll:true});h.scrollIntoView({block:'nearest'})}
  }else if(jumpBack.current){
   const {anchor,scroll,top,left}=jumpBack.current
   jumpBack.current=null
   if(anchor?.isConnected){
    anchor.focus({preventScroll:true})
    for(const [el,y,x] of scroll){el.scrollTop=y;el.scrollLeft=x}
    if(window.scrollX!==left||window.scrollY!==top)window.scrollTo(left,top)
   }
  }
 },[focusId,product])
 function rememberAnchor(anchor){
   if(product||!window.matchMedia?.(focusedWidth).matches)return
   const scroll=[]
   for(let node=anchor.parentElement;node;node=node.parentElement)
    if(node.scrollHeight>node.clientHeight||node.scrollWidth>node.clientWidth)scroll.push([node,node.scrollTop,node.scrollLeft])
   jumpBack.current={anchor,scroll,top:window.scrollY,left:window.scrollX}
 }
 const writable=session.desk_writes?.includes(endpoint)
 const available=(data?.rows||[]).filter(row=>row.batch_eligible)
 const isPicked=row=>selected.some(entry=>entry.line_id===row.line_id&&entry.signature===row.signature)
 const picked=available.filter(isPicked)
 const entries=rows=>rows.map(({line_id,signature})=>({line_id,signature}))
 function promptInvoice(rows){
  setInvoice(rows.filter(row=>row.invoice_decision==null))
  setChoices({})
 }
 async function confirmBatch(){
  if(batchBusy||invoice.length||!picked.length||draftDirty)return
  workingBatch(true);say('')
  try{
   const result=await post(endpoint,{action:'crosscheck',operation:'batch_confirm',entries:entries(picked),request_id:crypto.randomUUID()})
   setSelected([])
   const done=new Set(picked.map(row=>row.line_id))
   const pending=new Set(result.invoice_line_ids||[])
   choose(current=>current&&done.has(current.line_id)?{...current,price_review:{operation:'confirm'},price_confirmed:true,batch_eligible:false,invoice_eligible:pending.has(current.line_id)}:current)
   const blocks=Object.values(result.invoice_blocks||{})
   say('已确认 '+picked.length+' 条同价明细。'+(blocks.length?blocks.length+' 条暂不能登记开票需求：'+[...new Set(blocks)].join('；')+'。':''))
   promptInvoice(picked.filter(row=>pending.has(row.line_id)))
   retry()
  }catch(e){say(e.message)}finally{workingBatch(false)}
 }
 async function recordInvoice(){
  if(batchBusy||invoice.some(row=>!invoiceOptions.includes(choices[row.line_id])))return
  workingBatch(true);say('')
  const complete=[];let problem=''
  try{
   const decisions=Object.fromEntries(invoice.map(row=>[row.line_id,choices[row.line_id]]))
   const invoice_kind=choices[invoice[0].line_id]
   const need_invoice=invoice_kind!=='无需开票'
   const selection=new Set(Object.values(decisions)).size>1?{decisions}:{need_invoice,...(need_invoice?{invoice_kind}:{})}
   await post(endpoint,{action:'crosscheck',operation:'invoice_decision',entries:entries(invoice),...selection,request_id:crypto.randomUUID()})
   complete.push(...invoice.map(row=>row.line_id))
  }catch(e){problem=e.message}
  const done=new Set(complete)
  setInvoice(current=>current.filter(row=>!done.has(row.line_id)))
  choose(current=>current&&done.has(current.line_id)?{...current,invoice_decision:choices[current.line_id],invoice_eligible:false}:current)
  say((complete.length?'已登记 '+complete.length+' 条开票选择，未开票。':'')+(problem?' '+problem:''))
  if(complete.length)retry()
  workingBatch(false)
 }
 async function confirmPrice(x){
  if(confirmBusy)return
  setConfirmBusy(x.line_id);say('')
  try{
   const result=await post(endpoint,{action:'crosscheck',operation:'batch_confirm',entries:entries([x]),request_id:crypto.randomUUID()})
   const canInvoice=(result.invoice_line_ids||[]).includes(x.line_id)
   choose(current=>current?.line_id===x.line_id?{...current,price_review:{operation:'confirm'},price_confirmed:true,batch_eligible:false,invoice_eligible:canInvoice}:current)
   say('已确认两边同价，不修改原价。'+(result.invoice_blocks?.[x.line_id]||''))
   if(canInvoice)promptInvoice([x])
   retry()
  }catch(e){say(e.message)}finally{setConfirmBusy('')}
 }
 const [initialPending,setInitialPending]=useState(!!initialLine)
 useEffect(()=>{if(initialPending&&data){setInitialPending(false);const row=data.rows.find(x=>x.line_id===initialLine);if(row){choose(row);change(row.memo)}}},[initialPending,initialLine,data])
 function leave(){return !busy&&!batchBusy&&!confirmBusy&&((!draftDirty&&(!focus||value===focus.memo))||confirm('放弃还没保存的价格建议或校对意见？'))}
 function abandon(){return leave()&&(!invoice.length||confirm('先离开？已确认的价格会保留，尚未保存的开票选择不会登记。'))}
 function reset(keepSelection=false){choose(null);setDraft(null);setDraftDirty(false);change('');say('');if(!keepSelection){setSelected([]);jumpBack.current=null}}
 function filterBy(key){if(key!==filter&&leave()){reset();setFilter(key);skip(0)}}
 const countLabel=key=>data?.counts?.[key]??'—'
 async function save(){
  if(!value.trim()||busy)return
  setBusy(true)
  try{
   await post(endpoint,{action:page,line_id:focus.line_id,signature:focus.signature,value,request_id:crypto.randomUUID()})
   reset();say(product?'已保存个人产品备注':'已写入订单备注，原单和价格未变');retry()
  }catch(e){say(e.message)}finally{setBusy(false)}
 }
 const scopeLabel=admin?'全部订单':data?.order_pool?'共享订单池':data?.order_pool===false?'本人订单':'可见订单'
 return <Drawer title={product?'产品管理':'订单校对'} onClose={()=>{if(abandon())back()}} className={'sc-page'+(!product&&focus?' sc-check-focused':'')} canLeave={abandon}
  subtitle={product?scopeLabel+' · 商品与规格 · 可维护个人产品备注':admin?'报价与订单按客户编号、渠道、货号及规格核对':scopeLabel+' · 校对意见记录在订单备注中'}>
  <div className="sc-controls">
  {data?.stats&&<div className="sc-report"><strong>历史报价核对 · 11 月 25 日至 12 月 24 日</strong>
   <div>已找到报价 {data.stats['一致']+data.stats['价差']} 行　原单与报价同价 {data.stats['一致']} 行　原单与报价价差 {data.stats['价差']} 行</div>
   <small>已排除取消和赠品。下方只展示系统内订单快照，按双单号、货号与规格关联。</small></div>}
  <form className="row sc-search" onSubmit={e=>{e.preventDefault();if(leave()){reset();query(term.trim());skip(0)}}}>
   <input type="search" aria-label="查找商品或订单" placeholder={product?'品名、货号、品牌或条码':'订单号、网店单号、商品或品牌'} value={term} onChange={e=>input(e.target.value)} maxLength={80}/>
   {!product&&<label className="sc-brand-filter">品牌 <SmartSelect label="品牌筛选" value={brand} onChange={v=>{if(leave()){reset();changeBrand(v);skip(0)}}}
    options={[{value:'',label:'全部品牌'},...(brand&&!data?.brands?.some(b=>b.name===brand)?[{value:brand,label:brand}]:[]),
     ...(data?.brands||[]).map(b=>({value:b.name,label:b.name+'（'+b.orders+' 单 / '+b.lines+' 行）'}))]}/></label>}
   <Button type="submit" kind="primary">查找</Button>
  </form>
  {product?<div className="sc-tabs" role="group" aria-label="产品过滤">{['全部','档案待核','已记录'].map(k=>
    <button key={k} type="button" aria-pressed={filter===k} onClick={()=>filterBy(k)}>{k} <b>{countLabel(k)}</b></button>)}</div>:
   <div className="sc-filters" aria-label="订单校对筛选">
    <div className="sc-segments" role="group" aria-label="处理进度">{primaryFilters.map(k=>
     <button key={k} type="button" aria-pressed={filter===k} onClick={()=>filterBy(k)}>{k} <b>{countLabel(k)}</b></button>)}</div>
    <label className="sc-detailed">详细筛选 <select aria-label="详细筛选" value={detailFilters.includes(filter)?filter:''} onChange={e=>e.target.value&&filterBy(e.target.value)}>
     <option value="">选择细项</option>{detailFilters.map(k=><option key={k} value={k}>{k}（{countLabel(k)}）</option>)}
    </select></label>
   </div>}
  </div>
  {msg&&<div className="row"><p role="status">{msg}</p>{msg.startsWith('已登记 ')&&<Button onClick={()=>go({page:'trade',view:'orders'})}>查看分销订单</Button>}</div>}
  {invoice.length>0&&<section className="sc-invoice-prompt" aria-label="是否开票">
    <div className="between"><h3>是否开票</h3><Button disabled={batchBusy} onClick={()=>{setInvoice([]);setChoices({})}}>稍后决定</Button></div>
    <p className="sub">价格已确认。这里只登记需求，不会直接生成发票；需要开票的，仍需在分销订单里申请。</p>
    <div className="row">{invoiceOptions.map(kind=><Button key={kind} disabled={batchBusy}
     onClick={()=>setChoices(Object.fromEntries(invoice.map(row=>[row.line_id,kind])))}>全部{kind}</Button>)}</div>
    <div className="sc-invoice-entries">{invoice.map(row=><label key={row.line_id}><span>{row.order_no} · {row.goods_name||row.sku}</span>
     <select aria-label={'是否开票 '+row.order_no+' '+(row.goods_name||row.sku)} value={choices[row.line_id]||''} disabled={batchBusy}
      onChange={e=>{const value=e.target.value;setChoices(current=>({...current,[row.line_id]:value}))}}>
      <option value="">请选择</option>{invoiceOptions.map(kind=><option key={kind} value={kind}>{kind}</option>)}
     </select></label>)}</div>
    <Button kind="primary" disabled={batchBusy||invoice.some(row=>!invoiceOptions.includes(choices[row.line_id]))} onClick={recordInvoice}>保存开票选择</Button>
  </section>}
  {!product&&writable&&data&&picked.length>0&&<section className="sc-batch" aria-label="批量订单校对">
    <strong role="status">本页已选 {picked.length} 行</strong>
    <Button disabled={batchBusy} onClick={()=>setSelected([])}>取消选择</Button>
    <Button kind="primary" disabled={batchBusy||!!invoice.length||draftDirty} title={draftDirty?'请先保存或取消当前价格建议':undefined} onClick={confirmBatch}>批量确认同价</Button>
  </section>}
  {error?<p role="alert">{error} <Button onClick={retry}>重试</Button></p>:!data?<p role="status">正在读取授权订单…</p>:
   <div className={'sc-grid'+(focus?' sc-open':'')}><div className="sc-list" ref={listRef}>
    {!product&&<div className="sc-list-summary"><span>{brand?brand+' · ':''}筛选结果 {data.total} 行{writable?'；本页可确认 '+available.length+' 行':''}</span>
     {writable&&available.length>0&&<label><input type="checkbox" aria-label="全选本页可确认明细" checked={picked.length===available.length} disabled={batchBusy||!!invoice.length} onChange={e=>setSelected(e.target.checked?entries(available):[])}/> 全选本页</label>}</div>}
    {!data.total&&<p className="sub">当前范围内没有符合条件的{product?'商品':'订单行'}。</p>}
    {data.rows.map(x=><section className={product?'':'sc-price-card'} key={x.line_id}>
     {!product&&writable&&x.batch_eligible&&<label className="sc-row-pick"><input type="checkbox"
      aria-label={'选中订单明细 '+x.order_no+' '+(x.goods_name||x.sku)} checked={isPicked(x)} disabled={batchBusy||!!invoice.length}
      onChange={e=>{const on=e.target.checked;setSelected(current=>on?[...current.filter(line=>line.line_id!==x.line_id),...entries([x])]:current.filter(line=>line.line_id!==x.line_id))}}/> 加入本页批量校对</label>}
     <button className="sc-item" aria-pressed={focus?.line_id===x.line_id} onClick={e=>{if(leave()){if(focus?.line_id!==x.line_id){rememberAnchor(e.currentTarget);setDraft(null);setDraftDirty(false)}choose(x);change(x.memo);say('')}}}>
     <span><strong>{x.goods_name||x.sku}</strong><small>{[x.brand,x.sku,x.spec].filter(Boolean).join(' · ')}</small>
      {!product&&<small>吉客云 {x.order_no} · {x.ordered_at.slice(0,10)}</small>}{!product&&x.web_order_no&&<small>网店 {x.web_order_no}</small>}{x.distribution&&<small>{[x.distribution.client,x.distribution.entity,x.distribution.state].filter(Boolean).join(' · ')}</small>}{x.memo&&<small>已记录 · {x.memo}</small>}</span>
     <span className={x.state==='价差'&&!product?'sc-diff':''}>{product?x.count+' 行订单':x.state==='价差'?'原单与报价价差':x.state}
     <small>{product?(x.issue?'档案待核':'查看详情'):focusId===x.line_id?'正在核对':'查看详情 ›'}</small>
     {!product&&x.quote!=null&&<small>客户专属报价 {price(x.quote)}（另列）</small>}</span></button>
     {!product&&<div className="sc-line-price">
       <span>吉客云原单价 <strong>{price(x.source_sale_unit_cents==null?null:x.source_sale_unit_cents/100)}</strong></span>
       <span>ERP 销售单价 <strong>{price(x.local_sale_unit_cents==null?null:x.local_sale_unit_cents/100)}</strong></span>
       <span>{x.price_unit||'单位待核'} · {x.distribution_block?'分销待核':x.comparison}</span>
       {x.invoice_decision&&<span>开票选择：{x.invoice_decision}</span>}
       {x.price_review&&<span>{x.price_review.operation==='confirm'?'同价已核':'调价草稿已保存 · 未回写'}</span>}
     </div>}
     </section>)}
    <div className="row"><Button disabled={!offset} onClick={()=>{if(leave()){reset();skip(offset-30)}}}>上一页</Button>
     <small>{data.total?offset+1:0}–{offset+data.rows.length} / {data.total}</small>
     <Button disabled={offset+30>=data.total} onClick={()=>{if(leave()){reset();skip(offset+30)}}}>下一页</Button></div>
   </div>
   {focus&&<aside className={product?'':'sc-check-detail'} aria-label={product?'产品档案':'校对明细'}>
    <div className="between sc-detail-head"><h3 ref={detailHeading} tabIndex={-1}>{product?'产品档案':'校对明细'}</h3><Button onClick={()=>{if(leave())reset(true)}}>{product?'收起':'返回列表'}</Button></div>
    {!product&&position>=0&&<div className="hx-step" aria-label="本页连续核对">
     <Button disabled={position===0||busy||batchBusy||!!confirmBusy} onClick={()=>step(-1)}>上一条</Button>
     <small role="status">本页 {position+1} / {data.rows.length}</small>
     <Button disabled={position+1>=data.rows.length||busy||batchBusy||!!confirmBusy} onClick={()=>step(1)}>下一条</Button>
    </div>}
    {product?<><strong>{focus.goods_name}</strong><p>规格　{focus.spec||'未提供'}<br/>条码　{focus.barcode||'未提供'}<br/>品牌　{focus.brand||'待核对'}</p>
      <p>最近订单　{focus.order_no}<br/>网店订单　{focus.web_order_no||'未提供'}</p></>:<>
     <DistributionTerms terms={focus.distribution}/>
     <PriceOverview key={focus.line_id+':'+focus.signature} item={focus} writable={writable} editing={draft===focus.line_id}
      onDirty={()=>setDraftDirty(true)} toggleEdit={()=>{if(draft===focus.line_id&&draftDirty&&!confirm('放弃还没保存的价格建议？'))return;setDraftDirty(false);setDraft(draft===focus.line_id?null:focus.line_id)}}
      saveDraft={review=>{choose(current=>current?.line_id===focus.line_id?{...current,price_review:review}:current);setDraft(current=>current===focus.line_id?null:current);setDraftDirty(false);say('草稿已保存，未修改价格或回写吉客云');retry()}}/>
     {writable&&!focus.distribution_block&&focus.comparison==='两边同价'&&<div className="sc-detail-price">
      {focus.batch_eligible&&focus.price_review?.operation!=='confirm'?<Button kind="primary" disabled={!!confirmBusy||batchBusy||!!invoice.length} onClick={()=>confirmPrice(focus)}>确认同价</Button>:
       focus.invoice_eligible&&focus.invoice_decision==null?<Button disabled={batchBusy||!!invoice.length} onClick={()=>promptInvoice([focus])}>登记是否开票</Button>:
       focus.invoice_decision!=null?<span className="sc-compare-note">开票选择：{focus.invoice_decision}{focus.invoice_decision!=='无需开票'&&<Button onClick={()=>go({page:'trade',view:'orders',q:focus.order_no})}>查看分销订单</Button>}</span>:null}
      {!focus.batch_eligible&&!focus.price_confirmed&&focus.confirm_block_reason&&<p className="sc-compare-note">{focus.confirm_block_reason}</p>}
      {focus.price_confirmed&&!focus.invoice_decision&&focus.invoice_block_reason&&<p className="sc-compare-note">{focus.invoice_block_reason}</p>}
     </div>}
     <section className="sc-detail-meta" aria-label="商品与订单资料">
      <h4>商品与订单</h4><strong>{focus.goods_name||focus.sku}</strong>
      <dl><div><dt>规格</dt><dd>{focus.spec||'未提供'}</dd></div><div><dt>品牌</dt><dd>{focus.brand||'待核对'}</dd></div>
      <div><dt>货号</dt><dd>{focus.sku||'未提供'}</dd></div><div><dt>条码</dt><dd>{focus.barcode||'未提供'}</dd></div>
      <div><dt>吉客云订单</dt><dd>{focus.order_no}</dd></div><div><dt>网店订单</dt><dd>{focus.web_order_no||'未提供'}</dd></div>
      {focus.sheet&&<div><dt>报价单号</dt><dd>{focus.sheet}</dd></div>}</dl>
     </section></>}
    <div className="row sc-detail-links"><Button onClick={()=>openDesk('sales-desk',{order:focus,initial:'sale'})}>查看销售单</Button>
    {!product&&admin&&(session.full_suite||session.localContext==='acceptance')&&hasModule(session,'finance')&&session.desk_access?.includes('/api/sales-desk')&&
      <Button kind="link" onClick={()=>{if(leave())openDesk('sales-desk',{order:focus,initial:'price'})}}>查采购凭据</Button>}
    {canArchive&&<Button onClick={()=>go({page:'archive',initial:{order:focus.order_no}})}>关联资料</Button>}</div>
    {writable&&<section className={product?'':'sc-detail-notes'}><label>{product?'个人产品备注':'校对意见'}<textarea rows={product?4:3} maxLength={180} value={value} onChange={e=>change(e.target.value)} placeholder={product?'记录常用名称、包装或销售注意事项':'记录差异原因或需要财务复查的事项'}/></label>
    <Button kind={product?'primary':undefined} disabled={busy||!value.trim()||value===focus.memo} onClick={save}>{product?'保存产品备注':'写入订单备注'}</Button></section>}
   </aside>}</div>}
 </Drawer>
}
