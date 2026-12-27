import React,{useEffect,useMemo,useRef,useState} from 'react'
import {IconArrowLeft,IconChevronRight,IconSearch} from '@tabler/icons-react'
import {Button,Drawer,Tag,WorkspaceContext,money,number} from './ui.jsx'
import {useRead,post} from './liveApi.js'
import './DistributionCustomers.css'

const endpoint='/api/local-distribution'
const pageSize=12
const text=v=>String(v??'').toLowerCase()
const unique=xs=>[...new Set(xs.filter(Boolean))]
const sum=(rows,k)=>rows.reduce((s,r)=>s+(r[k]||0),0)
const pct=(v,total)=>total?(100*v/total).toLocaleString('zh-CN',{maximumFractionDigits:1})+'%':'—'
const cents=value=>{
 if(!/^\d{1,7}(\.\d{1,2})?$/.test(value))return null
 const [yuan,tail='']=value.split('.')
 const n=Number(yuan)*100+Number(tail.padEnd(2,'0'))
 return n>0&&n<=100000000?n:null
}
const productLabel=p=>[p.sku,p.spec,p.unit].filter(Boolean).join(' · ')
const variant=p=>[p.trade_sku,p.trade_spec,p.trade_unit].filter(Boolean).join(' · ')
const measurementWarning=p=>p.measurement_warning||(p.unit_issue&&'商品与平台计量单位不一致，请核实原始规格')
const canVerify=p=>p.packaging_review&&!p.issue&&!!p.trade_spec?.trim()
const matches=(haystack,q)=>q.trim().toLowerCase().split(/\s+/).every(word=>haystack.includes(word))

// A shop may use multiple fulfillment arrangements. Only the list aggregates them.
// Every detail request and every agreement still targets one exact group.
function shopsFor(groups){
 const byShop=new Map()
 for(const group of groups){
  const {account,channel}=group
  const key=JSON.stringify([channel,account])
  if(!byShop.has(key))byShop.set(key,{key,account,channel,parts:[]})
  byShop.get(key).parts.push(group)
 }
 return [...byShop.values()].map(shop=>{
  const {parts}=shop
  const agreements=parts.flatMap(p=>p.agreements)
  const fields=[shop.account,shop.channel,...parts.map(p=>p.order_type),
   ...agreements.flatMap(a=>[a.client,a.entity,a.reference,a.code])]
  const uncovered=sum(parts,'uncovered')
  const expired=parts.some(g=>g.expired)
  const pending=parts.some(g=>!g.agreements.length)||expired||!!uncovered
  return {...shop,search:text(fields.join(' ')),orders:sum(parts,'orders'),lines:sum(parts,'lines'),
   missing:sum(parts,'missing_count'),linked:sum(parts,'linked'),priced:sum(parts,'priced'),consistent:sum(parts,'consistent'),
   conflicts:sum(parts,'conflicts'),clients:unique(agreements.map(a=>a.client)),entities:unique(agreements.map(a=>a.entity)),
   expired,pending,uncovered,renewal:sum(parts,'renewal'),expiring:parts.some(g=>g.expiring)}
 }).sort((a,b)=>b.missing-a.missing||b.lines-a.lines)
}

function Pages({page,pages,set,label}){
 if(pages<=1)return null
 return <nav className="row" aria-label={label}>
  <Button disabled={!page} onClick={()=>set(page-1)}>上一页</Button>
  <small>{page+1} / {pages}</small>
  <Button disabled={page+1>=pages} onClick={()=>set(page+1)}>下一页</Button>
 </nav>
}
function Metrics({totals}){
 const {lines,linked,priced,consistent,conflicts}=totals
 return <div className="dc-metrics">
  <div><small>商品明细</small><strong>{number(lines)} 行</strong></div>
  {[[linked,'客户与结算主体'],[priced,'协议价覆盖'],[consistent,'同价且通过校对']].map(([count,name])=>
    <div key={name}><small>{name}</small><strong>{pct(count,lines)}</strong> <small>{number(count)} 行</small></div>)}
  <div className={conflicts?'dc-attention':''}><small>需核对</small><strong>{number(conflicts)} 行</strong></div>
 </div>
}
const filters=[
 ['全部',()=>true],['待确认',s=>s.pending,g=>!g.agreements.length||g.expired||g.uncovered],['已维护',s=>!s.pending],
 ['待续签',s=>s.expiring||s.renewal,g=>g.expiring||g.renewal],['已过期',s=>s.expired,g=>g.expired],
 ['未覆盖',s=>s.uncovered>0,g=>g.uncovered>0],['缺协议价',s=>s.linked>s.priced,g=>g.linked>g.priced],
 ['需核对',s=>s.conflicts>0,g=>g.conflicts>0]
]
function ShopList({data,select,paused,revision}){
 const [keyword,search]=useState(''),[channel,channelTo]=useState(''),[filter,choose]=useState(0),[page,toPage]=useState(0)
 const [exceptions,showOrders]=useState(false)
 const [orderFilter,remember]=useState({})
 const shops=useMemo(()=>shopsFor(data?.groups||[]),[data])
 if(!data)return <p role="status">正在归集渠道和店铺订单…</p>
 const channels=unique(shops.map(s=>s.channel))
 const found=shops.filter(s=>(!channel||s.channel===channel)&&matches(s.search,keyword))
 const rows=found.filter(filters[filter][1])
 const pages=Math.ceil(rows.length/pageSize),index=Math.min(page,Math.max(0,pages-1))
 const totals=Object.fromEntries(['lines','linked','priced','consistent','conflicts'].map(k=>[k,sum(rows,k)]))
 const byGroup=new Map(shops.flatMap(s=>s.parts.map(g=>[g.id,s])))
 function reset(){choose(0);search('');channelTo('');toPage(0)}
 return <div className="panel dc-index">
  <header className="dc-heading between">
   <div className="row"><h2>{exceptions?'异常订单':'店铺关系档案'}</h2>
    <small>{exceptions?'按商品行列出未关联、缺价及差异项':'以下按本地已确认的关系统计'}</small></div>
   <Button kind="soft" onClick={()=>showOrders(!exceptions)}>{exceptions?'返回店铺档案':'异常订单 · '+number(sum(data.groups,'exceptions'))+' 行'}</Button>
  </header>
  {data.start&&data.end&&<div className="dc-period"><small>下单日　{data.start} 至 {data.end}</small></div>}
  {!!data.excluded&&<div className="dc-period"><small className="dc-attention">另有 {number(data.excluded)} 行资料不完整或已隐去敏感信息，未参与自动关联。{!!data.excluded_missing&&'其中缺客户编号 '+number(data.excluded_missing)+' 行。'}</small></div>}
  {exceptions?<Orders {...{byGroup,paused,revision,remember,orderFilter}} locate={r=>select({...byGroup.get(r.group),target:r.group,focus:r})}/>:<>
  <div className="dc-tools">
   <label className="dc-find"><IconSearch aria-hidden size={17}/><input type="search" placeholder="店铺、客户、结算主体或协议" aria-label="搜索分销店铺" value={keyword} onChange={e=>{search(e.target.value);toPage(0)}}/></label>
   <select aria-label="销售渠道" value={channel} onChange={e=>{channelTo(e.target.value);toPage(0)}}>
    <option value="">全部销售渠道</option>{channels.map(ch=><option key={ch}>{ch}</option>)}
   </select>
   {Boolean(filter||channel||keyword)&&<Button kind="link" onClick={reset}>清空筛选</Button>}
  </div>
  <div className="dc-filter" role="group" aria-label="按维护进度筛选">
   {filters.map(([name,f],i)=><button key={name} aria-pressed={filter===i} onClick={()=>{choose(i);toPage(0)}}>{name} <b>{found.filter(f).length}</b></button>)}
  </div>
  {filters[filter][0]==='待续签'&&<p className="dc-tip">包含未来 30 天内到期的协议，以及到期后仍有订单未覆盖的店铺。</p>}
  <Metrics totals={totals}/>
  {!rows.length?<p className="empty">{shops.length?'没有符合筛选条件的店铺。':'当前权限范围内没有可维护的分销订单。'}</p>:<>
   <div className="dc-labels dc-grid"><span>店铺 / 渠道</span><span>订单规模</span><span>客户 / 结算主体</span><span>已关联 / 有协议价</span><span>操作</span></div>
   {rows.slice(index*pageSize,(index+1)*pageSize).map(s=>{
    const target=s.parts.find(filters[filter][2]||(()=>false))?.id
    const action=s.parts.every(g=>g.can_manage!==true)?'查看关系':s.expired||s.renewal?'查看续签':s.pending?'确认关系':'查看关系'
    return <button type="button" key={s.key} className="dc-shop dc-grid" onClick={()=>select({...s,target})}
     aria-label={s.account+' · '+s.channel+' · '+action}>
     <span className="dc-account"><strong>{s.account}</strong><small>{s.channel}{s.parts.length>1?' · '+s.parts.length+' 种交易方式':''}</small>
      {(s.expired||s.expiring)&&<small className="dc-attention">{s.expired?'协议已过期':'协议即将到期'}</small>}</span>
     <span className="dc-scale">{number(s.orders)} 单 · {number(s.lines)} 行<small>缺编号 {number(s.missing)} 行</small></span>
     <span className="dc-customer">
      {s.clients.length?<><strong>{s.clients.join(' / ')}</strong><small>{s.entities.join(' / ')}</small></>:<Tag tone="amber">待确认归属</Tag>}
      {!!s.uncovered&&<small className="dc-attention">{number(s.uncovered)} 行未覆盖{!!s.renewal&&' · 到期后 '+number(s.renewal)+' 行'}</small>}
      {!!s.conflicts&&<small className="dc-attention">{number(s.conflicts)} 行需核对</small>}
     </span>
     <span className="dc-meter"><span>{number(s.linked)} / {number(s.priced)} 行</span>
       <span className="dc-bar" aria-hidden><i style={{width:pct(s.linked,s.lines)}}/><i style={{width:pct(s.priced,s.lines)}}/></span>
     </span>
     <span className="dc-action">{action}<IconChevronRight aria-hidden size={15}/></span>
    </button>})}
   <div className="dc-bottom between"><small>共 {number(rows.length)} 家店铺 · 按原单缺少客户编号的行数排序</small>
    <Pages page={index} pages={pages} set={toPage} label="店铺列表翻页"/></div>
  </>}
  </>}
 </div>
}

function Orders({group,byGroup,locate,paused,revision,orderFilter={},remember}){
 const [query,search]=useState(orderFilter.query||''),[term,setTerm]=useState(query.trim())
 const [state,select]=useState(orderFilter.state??(group?'':'异常')),[page,at]=useState(orderFilter.page||0)
 useEffect(()=>{remember?.({query,state,page})},[query,state,page,remember])
 const index=useMemo(()=>new Map(group?.products.map(p=>[p.id,p])),[group])
 const anchor=useRef(null)
 const changing=query.trim()!==term
 useEffect(()=>{
  if(!changing)return
  const timer=setTimeout(()=>{setTerm(query.trim());at(0)},220)
  return ()=>clearTimeout(timer)
 },[query,changing])
 const params={...(group?{group:group.id}:{}),orders:1,page:page+1,size:pageSize,q:term,state}
 const {data,error,retry}=useRead(changing?'':endpoint+'?'+new URLSearchParams(params),{auto:!group,paused,revision})
 const total=data?.total||0,pages=Math.ceil(total/pageSize)
 const states=unique(['异常','未维护','未覆盖','待续签','缺协议价','冲突',state,...(data?.states||[])])
 useEffect(()=>{if(data&&page>=pages&&page>0)at(Math.max(0,pages-1))},[data,page,pages])
 function move(n){at(n);anchor.current?.scrollIntoView?.({block:'start'})}
 const stale=group&&data&&data.version!==group.version
 return <div ref={anchor} className="dc-orders">
  <div className="dc-tools">
   <input aria-label="搜索订单" type="search" maxLength={120} placeholder={group?'吉客云编号、网店单号或 SKU':'店铺、订单编号、网店单号或 SKU'} value={query} onChange={e=>search(e.target.value)}/>
   <select aria-label="关联结果" value={state} onChange={e=>{select(e.target.value);at(0)}}>
    {group&&<option value="">全部结果</option>}
    {states.filter(x=>group||x!=='协议价一致').map(x=><option key={x} value={x}>{x==='异常'?'全部异常':x}</option>)}
   </select>
  </div>
  {stale?<p role="alert">店铺资料已变更，请重新打开店铺核对。</p>:error?<p role="alert">{error} <Button onClick={retry}>重试</Button></p>:!data?
   <p role="status">正在读取订单…</p>:<>
  <div className="between"><small>共 {number(total)} 行</small><Pages pages={pages} page={page} set={move} label="订单翻页"/></div>
  {!total&&<p className="empty">当前条件下没有订单明细。</p>}
  {data.samples.map(r=>{
   const p=index.get(r.product)||r
   return <article key={r.line_id}>
    <div className="between"><strong>{p.name||r.goods_name||r.sku} · {r.day}</strong><Tag tone={r.conflict?'amber':r.consistent?'green':'gray'}>{r.state}</Tag></div>
    {!group&&<span className="dc-shop-label">{[r.account,r.channel,r.order_type].filter(Boolean).join(' · ')}</span>}
    {r.alert&&r.alert!==r.state&&<span className="dc-attention">{r.alert}</span>}
    <small>{productLabel(p)}　× {number(r.qty)}{variant(p)&&'　·　平台 '+variant(p)}</small>
    <div>吉客云编号　{r.order_no||'—'}</div><div>网店订单号　{r.web_order_no||'—'}</div>
    <small>{r.web_sub_order_no&&<>网店子订单号　{r.web_sub_order_no}　·　</>}<span title={r.line_id}>明细 ID 尾号　{r.line_id.slice(-10)}</span></small>
    <small>客户　{r.client||'待确认'}　·　结算主体　{r.entity||'待确认'}</small>
    <small>原单单价　{money(r.unit_cents)}　·　协议单价　{money(r.price_cents)}</small>
    {locate&&<Button kind="soft" disabled={!byGroup.has(r.group)} aria-label={'定位店铺 '+r.account+' '+r.order_no} onClick={()=>locate(r)}>定位店铺</Button>}
   </article>})}
  {total>pageSize&&<Pages pages={pages} page={page} set={move} label="订单底部翻页"/>}
  </>}
 </div>
}

const lastDay='2099-12-31'
const shiftDay=(day,n)=>new Date(Date.parse(day+'T00:00:00Z')+n*86400000).toISOString().slice(0,10)
function nextPeriod(group,focus){
 if(group.can_manage!==true)return
 // A gap can end at the next agreement. Never renew through it, even if it belongs to another salesperson.
 const rows=[...group.agreements].sort((a,b)=>b.end.localeCompare(a.end))
 const options=[]
 for(const [i,r] of rows.entries()){
  if(!r.can_revoke||r.end>=lastDay)continue
  const start=shiftDay(r.end,1)
  const maxEnd=i?shiftDay(rows[i-1].start,-1):lastDay
  if(start>maxEnd)continue
  options.push({id:r.id,client:r.client,code:r.code||'',entity:r.entity,start,maxEnd})
 }
 const current=rows.find(a=>a.start<=group.today&&a.end>=group.today)
 return (focus&&options.find(r=>r.start<=focus.day&&focus.day<=r.maxEnd))||
  options.find(r=>r.start<=group.today||r.id===current?.id)||options[0]
}
function Agreements({group,edit,revoke,focus,renew}){
 const canManage=group.can_manage===true
 const extension=nextPeriod(group,focus)
 const active=focus&&group.agreements.find(a=>a.start<=focus.day&&focus.day<=a.end)
 const first=active||group.agreements.find(a=>a.id===extension?.id)
 const records=first?[first,...group.agreements.filter(a=>a!==first)]:group.agreements
 return <div className="dc-records">
  <div className="between"><h3>关联记录</h3>{canManage&&<Button kind="soft" onClick={()=>edit(null)}>新增有效期</Button>}</div>
  {focus&&!active&&<p className="dc-attention">本单下单日期未被现有协议覆盖。</p>}
  {records.map(record=><article key={record.id}>
    {record===active&&<small className="dc-shop-label">本单下单日 {focus.day} 在此有效期内</small>}
    <div className="between"><strong>{record.client}</strong><Tag>{record.start} 至 {record.end}</Tag></div>
    {group.today&&record.end<group.today&&<small className="dc-attention">已过期 · 仅适用于有效期内的历史订单</small>}
    {record.party_issue&&<p className="dc-attention">已暂停自动关联 · {record.party_issue}</p>}
    <p>结算主体　{record.entity}</p>
    {canManage&&<small>客户编号　{record.code||'未提供'}　·　确认人　{record.actor}</small>}
    {canManage&&record.reference&&<small>依据　{record.reference}</small>}
    {record.prices?.length?<details><summary>协议价 · {record.prices.length} 款</summary>
     {record.prices.map(({product,cents,packaging_confirmed})=>{
       const p=group.products.find(x=>x.id===product)
       return <div key={product} className="between"><span>{p?[p.name,productLabel(p),variant(p),p.barcode].filter(Boolean).join(' · '):'当前订单无此规格'}
         {packaging_confirmed&&<small>交易规格已核对 · 按原单数量计价</small>}</span><strong>{money(cents)}</strong></div>
     })}</details>:<Tag tone="amber">未维护协议价</Tag>}
    {canManage&&record.can_revoke&&<div className="row">
     {extension?.id===record.id&&<Button kind="primary" onClick={()=>renew(extension)}>快速续签</Button>}
     <Button kind="soft" onClick={()=>edit(record)}>修改关系与价格</Button>
     <Button kind="link" onClick={()=>revoke(record)}>撤销关系</Button>
    </div>}
  </article>)}
 </div>
}

function PriceFields({products,prices,onChange,verified,onVerify,agreementId,focus}){
 const [query,search]=useState(''),[page,at]=useState(0)
 const selected=products.find(p=>p.id===focus?.product)
 const [mode,setMode]=useState(selected?'focus':'all')
 const packs=useMemo(()=>products.filter(p=>p.packaging_review&&!p.issue),[products])
 const choose=value=>{at(0);search('');setMode(value)}
 const offers=useMemo(()=>{
  const available=new Map()
  for(const p of products){
   if(p.issue||measurementWarning(p)||agreementId===undefined)continue
   const options=p.suggestions?.filter(s=>s.agreement_id===agreementId&&
    (s.source==='history'||s.source==='repeat'||(agreementId!==null&&s.source==='agreement'&&cents(prices[s.source_product])===s.cents))&&
    Number.isSafeInteger(s.cents)&&s.cents>0)
   if(options?.length===1)available.set(p.id,options[0])
  }
  return available
 },[products,agreementId,prices])
 const active=mode==='focus'&&!selected||mode==='offers'&&!offers.size||mode==='packs'&&!packs.length?'all':mode
 const visible=useMemo(()=>active==='focus'?[selected]:active==='packs'?packs:
  active==='offers'?products.filter(p=>offers.has(p.id)):products,[products,active,packs,selected,offers])
 const rows=useMemo(()=>query?visible.filter(p=>matches(text([p.name,productLabel(p),variant(p),p.barcode].join(' ')),query)):visible,[visible,query])
 const pages=Math.ceil(rows.length/pageSize),index=Math.min(page,Math.max(0,pages-1))
 const invalid=products.find(p=>prices[p.id]&&!cents(prices[p.id]))
 return <fieldset className="dc-price-list">
  <legend>协议单价 <small>选填 · 元 / 商品单位</small></legend>
  <p className="sub">原单价格仅供核对。未填价格的商品只关联客户和结算主体。</p>
  {(!!offers.size||selected||!!packs.length)&&<div className="dc-filter" role="group" aria-label="商品范围">
   <button type="button" aria-pressed={active==='all'} onClick={()=>choose('all')}>全部商品</button>
   {selected&&<button type="button" aria-pressed={active==='focus'} onClick={()=>choose('focus')}>当前异常规格</button>}
   {!!packs.length&&<button type="button" aria-pressed={active==='packs'} onClick={()=>choose('packs')}>包装复核 {packs.filter(p=>verified[p.id]).length}/{packs.length} 组</button>}
   {!!offers.size&&<button type="button" aria-pressed={active==='offers'} onClick={()=>choose('offers')}>有推荐 {offers.size}</button>}
  </div>}
  {active==='packs'&&<small>每组核实一次。保存后，同一协议有效期内，条码、商品与平台规格一致的后续订单可复用。不同计量不自动换算。</small>}
  {products.length>3&&!query&&visible===products&&<small>按原单行数排序。前 3 款涉及 {number(sum(products.slice(0,3),'lines'))} 行，可先核对高频商品。</small>}
  {products.length>8&&<>
   <div className="dc-tools">
    <input type="search" aria-label="查找商品规格" placeholder="商品名、SKU、规格或条码" value={query}
      onKeyDown={e=>{if(e.key==='Enter')e.preventDefault()}}
      onChange={e=>{search(e.target.value);at(0)}}/>
    <small>共 {rows.length} 款 · 全部已填 {products.filter(p=>prices[p.id]).length} 款</small>
   </div>
   <Pages page={index} pages={pages} set={at} label="商品翻页"/>
  </>}
  {!rows.length&&<small>没有符合条件的商品。</small>}
  {rows.slice(index*pageSize,(index+1)*pageSize).map(p=>{
    const offer=offers.get(p.id)
    const val=prices[p.id]||'',invalid=!!val&&!cents(val)
    const range=p.min_cents?money(p.min_cents)+(p.min_cents!==p.max_cents?' 至 '+money(p.max_cents):''):'—'
    return <div key={p.id} className="dc-product">
     <div>
      <strong>{p.name}</strong>
      <small>{productLabel(p)}　·　{number(p.lines)} 行</small>
      {p.barcode&&<small>条码　{p.barcode}</small>}
      {variant(p)&&<small>平台　{variant(p)}</small>}
      <small>原单单价　{range}</small>
      {p.issue&&<span className="dc-attention">{p.issue}</span>}
      {measurementWarning(p)&&<small className="dc-attention">{measurementWarning(p)}</small>}
      {p.packaging_review&&!p.issue&&!verified[p.id]&&<span className="dc-attention">包装待复核 · 同价仍需核实{!canVerify(p)&&'，缺交易规格'}</span>}
     </div>
     {p.issue?<Tag tone="amber">资料待核</Tag>:<label>协议价{p.unit&&' / '+p.unit}
       <input inputMode="decimal" value={val} aria-invalid={invalid} aria-label={'协议单价 '+[p.name,productLabel(p),variant(p),p.barcode].filter(Boolean).join(' ')}
        placeholder="待补" onChange={e=>onChange(p.id,e.target.value)}/>
       {invalid&&<small className="dc-attention">0.01 至 100 万元，最多两位小数</small>}
     </label>}
     {offer&&<div className="dc-offer">
      <div>
       <strong>{offer.source==='agreement'?'同协议其他规格':'历史实售价'} {money(offer.cents)}</strong>
       <small>参考规格　{offer.source_spec||'平台未标明'} · 本规格涉及 {number(offer.lines)} 行</small>
       {offer.source==='repeat'&&<small>同店同规格 {number(offer.days)} 天、{number(offer.orders)} 单实售价相同。</small>}
       <small>{offer.source!=='agreement'?'仅供比对，核实协议后再填入。':'需核实两种规格和计价单位。'}</small>
      </div>
      {!val&&<Button kind="link" aria-label={'核实后填入 '+p.sku+' '+offer.source_spec} onClick={()=>onChange(p.id,(offer.cents/100).toFixed(2))}>核实后填入</Button>}
     </div>}
     {canVerify(p)&&<label className="dc-verify">
       <input type="checkbox" checked={!!verified[p.id]} disabled={!val||invalid}
         aria-label={'已核对交易规格，按原单数量计价 '+p.sku+' '+p.trade_spec}
         onChange={e=>onVerify(p.id,e.target.checked)}/>
       已核对交易规格，按原单数量计价
     </label>}
    </div>
  })}
  <Pages page={index} pages={pages} set={at} label="商品底部翻页"/>
  {invalid&&<Button kind="link" onClick={()=>{choose('all');at(Math.floor(products.indexOf(invalid)/pageSize))}}>请检查 {invalid.sku} 的单价</Button>}
 </fieldset>
}
const emptyDraft={client:'',code:'',entity:'',reference:'',start:'',end:''}
function Edit({group,record,renewal,revoking,cancel,saved,hasRecords,busy,setBusy,refresh,dirty,focus,guard}){
 const prefill=!record&&!renewal&&!hasRecords&&group.prefill
 const [draft,setDraft]=useState(()=>Object.fromEntries(Object.keys(emptyDraft).map(k=>[k,(record||renewal||prefill)?.[k]||''])))
 const codes=group.known_codes||[],clients=group.known_clients||[]
 const candidate=!record&&!renewal&&group.candidate
 const identities=[codes.length&&'本店原单已有客户编号 '+codes.join('、'),clients.length&&'已有归属 '+clients.join('、')].filter(Boolean).join(' · ')||
   (candidate&&'本店原单　'+candidate.client+' · '+candidate.code)
 const [prices,price]=useState(()=>Object.fromEntries((record?.prices||[]).map(p=>[p.product,(p.cents/100).toFixed(2)])))
 const [verified,verify]=useState(()=>{
   const options=new Set(group.products.filter(canVerify).map(p=>p.id))
   return Object.fromEntries((record?.prices||[]).filter(p=>options.has(p.product)&&p.packaging_confirmed===true).map(p=>[p.product,true]))
 })
 const [cleared,setCleared]=useState(false)
 // Stage the proposed identity separately so a typo never erases a saved or unsaved quote.
 const [pending,stage]=useState(null)
 const sameAgreement=record&&Object.keys(emptyDraft).every(k=>draft[k].trim()===(record[k]||''))
 const agreementId=record?(sameAgreement?record.id:undefined):renewal?undefined:null
 const [reason,explain]=useState(''),[preview,show]=useState(null),[error,fail]=useState(''),[blocked,block]=useState(false)
 const request=useRef(null),review=useRef(null)
 useEffect(()=>()=>request.current?.abort(),[])
 useEffect(()=>{if(preview||error)review.current?.scrollIntoView?.({block:'nearest'})},[preview,error])
 const entered=Object.entries(prices).filter(([,v])=>v!=='')
 const eligible=useMemo(()=>new Set(group.products.filter(p=>!p.issue).map(p=>p.id)),[group.products])
 const unmatched=entered.filter(([id])=>!eligible.has(id))
 const badPrice=unmatched.length>0||entered.some(([,v])=>!cents(v))
 const overlaps=group.agreements.some(x=>x.id!==record?.id&&x.start<=draft.end&&draft.start<=x.end)
 const dateIssue=draft.start&&draft.end&&(
  draft.start<'2000-01-01'||draft.end>lastDay?'协议日期须在 2000 年至 2099 年之间':
  draft.start>draft.end?'到期日不能早于生效日':overlaps?'与已有有效期重叠，请修改日期或编辑原记录':'')
 function update(changes){
   const key=['client','code','entity'].find(k=>k in changes&&changes[k].trim()!==draft[k].trim())
   if(key){
     const replaceIdentity=key==='client'||key==='code'
     const paired=key==='client'?(draft.code||draft.entity):key==='code'&&draft.code&&draft.entity
     const hasPrices=entered.length||draft.reference||Object.values(verified).some(Boolean)
     const hasDates=draft.start||draft.end
     if(paired||hasPrices||draft[key]&&hasDates||pending){
       stage({key,changes,replaceIdentity,dirty:pending?.dirty??dirty.current})
       dirty.current=true
       show(null);fail('')
       return
     }
   }
   if(pending){
     if(pending.key in changes){dirty.current=pending.dirty;stage(null)}
     return
   }
   dirty.current=true
   show(null);fail('');setDraft(old=>({...old,...changes}))
 }
 function confirmChange(){
   const {key,changes,replaceIdentity}=pending
   const keep=replaceIdentity?{}:{client:draft.client,code:draft.code}
   if(key==='code'&&!draft.code)keep.client=draft.client
   price({});verify({});setDraft({...emptyDraft,...keep,...changes})
   dirty.current=true
   stage(null);setCleared(true);show(null);fail('')
 }
 function proposeValue(k){
   return pending?.changes[k]??draft[k]
 }
 function changePrice(id,value){
   price(old=>({...old,[id]:value}))
   verify(old=>({...old,[id]:false}))
   update({})
 }
 function checkSpec(id,yes){
   verify(old=>({...old,[id]:yes}))
   update({})
 }
 function field(k,label,params={}){
   return <label>{label}<input name={k} type="text" required maxLength={120} value={proposeValue(k)} disabled={!!pending&&pending.key!==k} onChange={e=>update({[k]:e.target.value})} {...params}/></label>
 }
 async function run(action){
  if(request.current||blocked||pending)return
  if(revoking&&!reason.trim()){fail('请填写撤销原因');return}
  if(!revoking){
   if(!draft.client.trim()||!draft.entity.trim()||!draft.reference.trim()||!draft.start||!draft.end){fail('请补齐客户、结算主体、依据及有效期');return}
   if(dateIssue||badPrice){fail(dateIssue||'请检查协议单价和商品资料');return}
  }
  const ctrl=new AbortController()
  request.current=ctrl;setBusy(true);fail('')
  const fields=Object.fromEntries(Object.entries(draft).map(([k,v])=>[k,v.trim()]))
  const payload=revoking?{reason:reason.trim()}:{...fields,prices:entered.map(([product,v])=>({
    product,cents:cents(v),packaging_confirmed:verified[product]===true
  }))}
  try{
    const result=await post(endpoint,{action,group:group.id,version:group.version,...(record?{id:record.id}:{}),...payload},{signal:ctrl.signal})
    if(ctrl.signal.aborted)return
    if(action==='preview'){
      if(!Number.isInteger(result.linked))throw Error('试算结果不完整，未保存。')
      show(result)
    }else{
      if(!result.ok)throw Error('未确认提交结果，请刷新核对')
      saved(revoking?'已撤销此关系。':record?'已更新关系和协议价。':renewal?'已新增有效期，原协议保留。':'已在本地确认关系。')
    }
  }catch(e){
   if(!ctrl.signal.aborted){
    if([401,403,404].includes(e.status)){refresh();return}
    block(e.status===409||(!e.status&&action!=='preview'))
    fail(e.message||'提交失败，请重新核对。')
   }
  }finally{
   request.current=null
   if(!ctrl.signal.aborted)setBusy(false)
  }
 }
 const label=revoking?'确认撤销':record?'确认修改':renewal?'确认续签':'确认关联'
 return <form className="dc-form" onSubmit={e=>{e.preventDefault();if(!preview&&!revoking)run('preview')}}>
  <fieldset disabled={busy||blocked} className="dc-fields">
   {revoking?<>
    <h3>撤销关系 · {record.client}</h3>
    <p>{record.entity}　·　{record.start} 至 {record.end}</p>
    <p>撤销后该有效期的关系与协议价格将停止自动引用。</p>
    <label>撤销原因<input required maxLength={160} placeholder="说明撤销依据" value={reason} onChange={e=>{dirty.current=true;explain(e.target.value);fail('')}}/></label>
   </>:<>
    <h3>{record?'修改客户关系与协议价':renewal?'快速续签 · 新增有效期':'确认分销关系'}</h3>
    {renewal&&<small>原协议保留。请补充新依据和到期日，重新核对协议价与包装。需变更客户或生效日，请返回记录选择「新增有效期」。</small>}
    {prefill&&!cleared&&<div className="dc-suggestion dc-original">
      <div><strong>吉客云已带入客户名称{prefill.code?'、客户编号':''}{prefill.entity?'、结算对象':''}</strong>
       <small>{number(prefill.lines)} 行名称一致 · {number(prefill.coded)} 行有编号。{prefill.entity?'核实后再保存。':'原单无完整结算对象，请核实收款主体。'}</small>
      </div>
    </div>}
    {!prefill&&identities&&<div className="dc-suggestion dc-original">
     <div><strong tabIndex={0} title={identities}>{identities}</strong><small>需与有效期内的订单一致</small></div>
     {candidate?<Button kind="link" disabled={!!pending} onClick={()=>update({client:candidate.client,code:candidate.code||''})}>带入候选</Button>:
      !renewal&&codes.length===1&&draft.code!==codes[0]&&<Button kind="link" disabled={!!pending} onClick={()=>update({code:codes[0]})}>填入编号</Button>}
    </div>}
    <div className="dc-two">
      {field('client','客户名称',{readOnly:!!renewal,placeholder:'实际下单客户'})}
      {field('code','吉客云客户编号（选填）',{readOnly:!!renewal,required:false,maxLength:80,placeholder:renewal?'未提供':'核实后填写'})}
    </div>
    <label><span className="between">结算主体{!renewal&&<Button kind="link" disabled={!draft.client.trim()||!!pending} onClick={()=>update({entity:draft.client})}>同客户名称</Button>}</span>
      <input name="entity" required readOnly={!!renewal} maxLength={120} placeholder="与谁对账、收款" value={proposeValue('entity')} disabled={!!pending&&pending.key!=='entity'} onChange={e=>update({entity:e.target.value})}/></label>
    {pending?<div role="alert" className="dc-confirm-party">
     <strong>{pending.replaceIdentity?'切换客户前，请确认清空关联资料':'更换结算主体前，请重新核对协议'}</strong>
     <small>{pending.replaceIdentity?'原客户的编号、结算主体、':''}协议依据、有效期、已填价格与包装确认将从本次草稿移除。已保存的档案不变。</small>
     <div className="row"><Button onClick={()=>{dirty.current=pending.dirty;stage(null)}}>保留原资料</Button>
      <Button kind="soft" onClick={confirmChange}>切换并清空</Button></div>
    </div>:cleared&&<small role="status" className="dc-attention">客户或结算主体已变更，请重新填写确认依据和适用的协议价。原记录在提交前不变。</small>}
    {field('reference','确认依据',{maxLength:200,placeholder:'合同编号、有效报价单或书面确认记录'})}
    <div className="dc-two">
     {field('start','生效日期',{readOnly:!!renewal,type:'date',min:'2000-01-01',max:lastDay})}
     {field('end','到期日期',{type:'date',min:renewal?.start||'2000-01-01',max:renewal?.maxEnd||lastDay})}
    </div>
    <small className={dateIssue?'dc-attention':''}>{dateIssue||(renewal?.maxEnd<lastDay?'下一份协议已生效或排期，本次最晚可续至 '+renewal.maxEnd:'按下单日期匹配，含首尾两天。同店不同交易方式单独维护。')}</small>
    {!pending&&!!unmatched.length&&<div className="dc-suggestion">
     <span>{unmatched.length} 款原协议价在本批订单中没有可匹配规格。可取消修改，也可移除后重新试算。</span>
     <Button kind="link" onClick={()=>{price(Object.fromEntries(entered.filter(([id])=>eligible.has(id))));update({})}}>移除失效项</Button>
    </div>}
    {!pending&&<PriceFields products={group.products} prices={prices} verified={verified} onChange={changePrice} onVerify={checkSpec} {...{agreementId,focus}}/>}
   </>}
  </fieldset>
  <div ref={review} className="dc-result">
   {preview&&<div role="status" className="dc-review">
    <h3>本次关系试算 · 尚未保存</h3>
    <p>{draft.client} → {draft.entity}　·　{entered.length?entered.length+' 款协议价':'仅确认关系'}
     {entered.some(([id])=>verified[id])&&' · 已核对 '+entered.filter(([id])=>verified[id]).length+' 款交易规格'}</p>
    <small>{draft.start} 至 {draft.end}　·　{draft.reference}　·　全组所有有效期合计 {number(group.lines)} 行，含本次变更</small>
    <Metrics totals={{lines:group.lines,...preview}}/>
   </div>}
   {error&&<p role="alert" className="dc-error">{error}</p>}
  </div>
  <div className="dc-submit row">
   {hasRecords&&<Button disabled={busy} onClick={cancel}>返回记录</Button>}
   {blocked?<Button onClick={()=>guard(refresh)}>重新加载</Button>:revoking||preview?
    <Button kind="primary" disabled={busy||(revoking&&!reason.trim())} onClick={e=>{if(e.detail<=1)run(revoking?'revoke':record?'amend':'confirm')}}>{busy?'处理中…':label}</Button>:
    <Button kind="primary" type="submit" disabled={busy||!!pending||!!dateIssue||badPrice||!!renewal&&(!draft.reference.trim()||!draft.end)}>{busy?'正在试算…':'试算'}</Button>}
   <small>仅保存在本地 ERP，不回写吉客云。</small>
  </div>
 </form>
}

function GroupPanel({group,busy,setBusy,saved,refresh,dirty,guard,focus,revision}){
 const hasRecords=!!group.agreements.length,canManage=group.can_manage===true
 const [view,change]=useState(hasRecords?'records':'edit'),[record,choose]=useState(null)
 const [orders,list]=useState(false)
 const [orderFilter,remember]=useState({})
 const summary=useRef(null)
 React.useLayoutEffect(()=>{summary.current?.closest('.drawer-body')?.scrollTo?.({top:0})},[view,orders,group.id])
 function pick(mode,item){dirty.current=false;change(mode);choose(item)}
 return <>
  <div className="dc-summary" ref={summary}>
   <div className="between"><strong>{number(group.orders)} 单 · {number(group.lines)} 行</strong>
    <Button kind="link" disabled={busy} onClick={()=>list(!orders)}>{orders?'返回关系维护':'查看订单明细'}</Button>
   </div>
   {group.start&&group.end&&<small>下单日　{group.start} 至 {group.end}</small>}
   <small>已关联 {number(group.linked)} 行 · 协议价覆盖 {number(group.priced)} 行 · 同价通过 {number(group.consistent)} 行</small>
   {!!group.uncovered&&<small className="dc-attention">未覆盖 {number(group.uncovered)} 行{!!group.renewal&&'，其中到期后 '+number(group.renewal)+' 行'}</small>}
  </div>
  {focus&&<p className="dc-focus"><strong>已定位　{focus.order_no}</strong> · {focus.goods_name} · {focus.sku}
   <small>{focus.day} · {focus.state}{focus.alert&&focus.alert!==focus.state&&' · '+focus.alert}</small></p>}
  {group.warning&&<p className="dc-attention">{group.warning}</p>}
  {!canManage&&!group.warning&&<p className="dc-attention">你可以查看负责的订单。客户归属和协议由主管统一维护。</p>}
  <div hidden={orders}>
   {view==='records'?<Agreements group={group} focus={focus} edit={r=>pick('edit',r)} revoke={r=>pick('revoke',r)} renew={r=>pick('renew',r)}/>:
    canManage&&<Edit {...{group,hasRecords,busy,setBusy,saved,refresh,dirty,guard,focus}} record={view==='renew'?null:record}
      renewal={view==='renew'?record:null} revoking={view==='revoke'} cancel={()=>guard(()=>pick('records',null))}/>}
  </div>
  {orders&&<Orders {...{group,revision,orderFilter,remember}}/>}
 </>
}

function Detail({shop,close,revision,updated}){
 const [groupId,select]=useState(shop.target||shop.parts.find(p=>!p.agreements.length||p.expired||p.uncovered)?.id||shop.parts[0].id)
 const [busy,setBusy]=useState(false),[notice,notify]=useState(''),[confirmLeave,prompt]=useState(null)
 const dirty=useRef(false)
 const workspace=React.useContext(WorkspaceContext)?.guard
 const active=shop.parts.find(p=>p.id===groupId)
 const {data,error,retry}=useRead(endpoint+'?'+new URLSearchParams({group:groupId}),{revision})
 React.useLayoutEffect(()=>{
  // The modal blocks rail clicks. The browser back button and a page reload still need protection.
  const check=()=>!busy&&(!dirty.current||window.confirm('放弃未保存的分销关系修改？'))
  function unload(e){
    if(busy||dirty.current){e.preventDefault();e.returnValue=''}
  }
  if(workspace)workspace.current=check
  window.addEventListener('beforeunload',unload)
  return ()=>{
   if(workspace?.current===check)workspace.current=null
   window.removeEventListener('beforeunload',unload)
  }
 },[workspace,busy])
 function guard(leave){
  if(busy)return
  if(dirty.current){prompt({leave});return}
  leave()
 }
 function move(next){
  guard(()=>{
   notify('')
   if(next===null)close()
   else select(next)
  })
 }
 function refresh(){
  dirty.current=false
  prompt(null)
  updated()
  retry()
 }
 function saved(message){
  notify(message)
  refresh()
 }
 return <WorkspaceContext.Provider value={null}>
  <Drawer className="dc-drawer" onClose={()=>move(null)} title={shop.account}
    subtitle={shop.channel+' · '+active.order_type}
    footer={confirmLeave&&<div className="between dc-discard" role="alert"><span>放弃未保存的修改？</span>
      <div className="row"><Button onClick={()=>prompt(null)}>继续填写</Button>
       <Button kind="soft" disabled={busy} onClick={()=>{dirty.current=false;prompt(null);confirmLeave.leave()}}>放弃修改</Button></div></div>}>
   <div inert={!!confirmLeave}>
    {shop.parts.length>1&&<div className="dc-filter" role="group" aria-label="交易方式">{shop.parts.map(p=>
     <button key={p.id} disabled={busy} aria-pressed={groupId===p.id} onClick={()=>{if(groupId!==p.id)move(p.id)}}>{p.order_type} · {number(p.lines)} 行</button>)}</div>}
    {notice&&<p className="dc-note" role="status">{notice}</p>}
    {error?<p role="alert">{error} <Button onClick={retry}>重试</Button></p>:!data?<p role="status">正在读取订单与关系…</p>:
     data.id!==groupId?<p role="alert">店铺资料已变化，请重新选择。</p>:
     <GroupPanel key={groupId} group={data} focus={shop.focus?.group===groupId&&!notice?shop.focus:null} {...{busy,setBusy,saved,refresh,dirty,guard,revision}}/>}
   </div>
  </Drawer>
 </WorkspaceContext.Provider>
}

function Directory({revision,initialShop}){
 const [shop,open]=useState(null)
 const {data,error,retry,stale}=useRead(endpoint,{auto:true,paused:!!shop,revision})
 const launched=useRef(false)
 const [unavailable,showError]=useState(false)
 useEffect(()=>{
  if(!initialShop||!data||error||stale||launched.current||shop)return
  launched.current=true
  // Resolve a requested group only inside this account's current authorized directory.
  const target=shopsFor(data.groups||[]).find(s=>s.parts.some(g=>g.id===initialShop))
  if(target)open({...target,target:initialShop})
  else showError(true)
 },[initialShop,data,error,stale,shop])
 return <>
  {unavailable&&<p className="live-warn" role="status">当前列表没有该店铺，请核对订单范围或选择其他店铺。</p>}
  {error?<div className="panel panel-body" role="alert">{error} <Button onClick={retry}>重试</Button></div>:
    <ShopList data={data} select={open} paused={!!shop} revision={revision}/>}
  {shop&&!error&&<Detail {...{shop,revision}} close={()=>open(null)} updated={retry}/>}
 </>
}
export default function DistributionCustomers({session,back,revision=0,children,initialShop}){
 return <section data-workspace-page="" className="workspace-page dc-page" aria-label="分销客户关系维护">
  <header className="workspace-head">
   {back&&<Button className="workspace-back" aria-label="返回上一页" onClick={back}><IconArrowLeft size={18}/></Button>}
   <div><h1>分销客户关系维护</h1><p className="sub">确认一次，后续同渠道、店铺和交易方式的订单按有效期自动关联。</p></div>
   <div className="workspace-tools"><Tag tone="green">仅本地 · 吉客云只读</Tag></div>
  </header>
  <React.Fragment key={JSON.stringify([session?.preferenceScope,session?.role,session?.username])}>
   {children}
   <Directory key={initialShop||''} revision={revision} initialShop={initialShop}/>
  </React.Fragment>
 </section>
}
