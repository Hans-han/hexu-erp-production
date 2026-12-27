import DateRange from './DateRange.jsx'
import React,{useMemo,useRef,useState} from 'react'
import {useLocalBook} from './localBook.js'
import {Button,Drawer,Tag,money,number} from './ui.jsx'
import {useRead} from './liveApi.js'
import SalesPerformance from './SalesPerformance.jsx'
import './localAccounts.css'

const statuses={all:'全部订单',difference:'金额不符',review:'需核实',missing:'缺凭证',matched:'金额一致'}
const origins={sales:'销售财务单',settlement:'结算单',payable:'应付单',customer_balance:'客户余额',supplier_balance:'供应商余额'}
const kinds={income:'进款单',receipt:'收款单',expense:'费用单',adInvoice:'广告发票'}
const kindsByPage={'进款单':'income','收款单':'receipt','费用管理':'expense','广告发票结算中心':'adInvoice'}
const isAmount=Number.isSafeInteger
const sum=values=>values.length&&values.every(isAmount)&&isAmount(values.reduce((a,b)=>a+b,0))?values.reduce((a,b)=>a+b,0):null
const search=(q,...parts)=>parts.some(v=>String(v||'').toLowerCase().includes(q.trim().toLowerCase()))
const heading=(title,caption,action)=><header className="la-head"><div><h2>{title}</h2><p>{caption}</p></div>{action}</header>
const cell=(primary,secondary)=><>{primary||'—'}<small>{secondary||'—'}</small></>
const desk=(go,initial)=>go({desk:'collection-desk',initial})
function Metrics({items}){
  return <div className="la-metrics">{items.map(([name,value])=><div key={name}><small>{name}</small><strong>{value}</strong></div>)}</div>
}
function Page({offset,limit=25,total,set}){
  if(total<=limit&&!offset)return null
  return <div className="la-page">
    <Button disabled={!offset} onClick={()=>set(Math.max(0,offset-limit))}>上一页</Button>
    <span>{1+Math.floor(offset/limit)} / {Math.max(1,Math.ceil(total/limit))} 页</span>
    <Button disabled={offset+limit>=total} onClick={()=>set(offset+limit)}>下一页</Button>
  </div>
}
function Table({cols,rows,empty='当前筛选没有匹配项'}){
  return rows.length?<div className="table-wrap la-table"><table><thead><tr>{cols.map(c=><th key={c}>{c}</th>)}</tr></thead>
    <tbody>{rows.map((row,i)=><tr key={i}>{row.map((v,j)=><td data-cell={cols[j]} key={j}>{v}</td>)}</tr>)}</tbody></table></div>:
    <div className="la-empty">{empty}</div>
}
function Read({req,children}){
  if(req.error)return <div role="alert" className="la-empty">{req.error} <Button onClick={req.retry}>重试</Button></div>
  if(!req.data)return <div role="status" className="la-empty">正在核对系统记录…</div>
  return <>{req.stale&&<p className="la-note">更新延迟，当前展示上次记录。</p>}{children(req.data)}</>
}
function Search({placeholder,submit}){
  const [term,set]=useState('')
  return <form className="la-bar" onSubmit={e=>{e.preventDefault();submit(term.trim())}}>
    <input aria-label={placeholder} type="search" maxLength={120} value={term} placeholder={placeholder}
      onChange={e=>{set(e.target.value);if(!e.target.value)submit('')}}/>
    <Button kind="soft" type="submit">查询</Button>
  </form>
}

function Match({go,openFeature,session}){
  const [historic,archive]=useState(false)
  const [query,set]=useState({offset:0,status:'all',keyword:''})
  const [detail,select]=useState(null)
  const req=useRead('/api/local-match?'+new URLSearchParams({...query,...(historic?{history:1}:{})}),{auto:true})
  const change=next=>set({...query,offset:0,...next})
  return <section className="panel la-panel">
    {heading('订单对账','逐单核对订单应收、已审核结算与财务应收。金额相符仍需另核到账。',<Button onClick={()=>openFeature('财务结算')}>查结算单</Button>)}
    {session.historyAccess&&<Button kind="soft" onClick={()=>{archive(!historic);select(null);change({status:'all'})}}>{historic?'返回近期对账':'查历史订单'}</Button>}
    <Search placeholder="客户、吉客云 / 网店单号、结算单或财务单" submit={keyword=>change({keyword})}/>
    <Read req={req}>{d=><>
      <div className="la-counts">{Object.entries(statuses).map(([s,name])=><button key={s} type="button" aria-pressed={query.status===s} onClick={()=>change({status:s})}>
        {name} <strong>{number(d.counts[s])}</strong></button>)}</div>
      {d.observed_at&&<p className="la-note">吉客云同步 {d.observed_at?.slice(0,16)}
       {d.prepared_at&&<small> · 后台计算 {d.prepared_at}</small>}</p>}
      {d.budget&&<p className="la-note" role="status">本机采集{d.budget.state} · 今日已知 {d.budget.known} / 300 次 · 历史补采可用 {d.budget.history} 次</p>}
      {d.coverage&&<p className="la-note">订单覆盖 {number(d.coverage.days)} / {number(d.coverage.expected)} 天 · 缺 {number(d.coverage.expected-d.coverage.days)} 天，缺失日期不计为零。</p>}
      {d.excluded_count>0&&<details className="la-origin"><summary>另有 {number(d.excluded_count)} 单数量异常 · 待核对，未计入销售</summary>
        <Table cols={['吉客云 / 网店订单号','下单时间','订单状态','货号','数量','原单金额（元）']} rows={d.excluded_rows.map(r=>[cell(r.order_no,r.web_order_no),r.ordered_at,r.status,r.sku,r.qty,r.amount])}/>
        {d.excluded_rows.length===50&&<p>仅列出最近 50 行</p>}
      </details>}
      {d.reasons&&<details className="la-origin"><summary>有订单应收 {number(d.due_known)} 单 · 查看核对结果分布</summary>
        {Object.entries(d.reasons).sort((a,b)=>b[1]-a[1]).map(([reason,count])=><div key={reason}>{reason}　<b>{number(count)} 单</b></div>)}
      </details>}
      {d.sources?.sales?.total===0&&d.sources?.settlement?.total===0&&<p role="status" className="la-note">本期未查到销售财务单或结算单。订单金额仅供核对，未据此登记收款。{d.sources?.customer_balance?.sync_error&&' 客户余额暂未取得。'}</p>}
      <details className="la-origin"><summary>{d.start.slice(0,10)} 至 {d.end.slice(0,10)} · 查看单据来源</summary>
        {Object.entries(origins).map(([key,label])=>{
          const x=d.sources[key]
          return <div key={key}><b>{label}</b>　{x.origin==='local'?'系统原单':x.origin==='observation'?'仅同步状态':'未接入'}　
            {x.sync_error==='validation'?'来源校验未通过':x.sync_error==='upstream_null'?'吉客云返回异常':x.sync_error?'采集未完成':x.total==null?'暂无记录':number(x.total)+' 条'}
            {x.state==='stale'?' · 已过期':''}　{x.observed_at||x.attempted_at}</div>
        })}
      </details>
      <Table cols={['吉客云 / 网店订单号','客户 / 下单时间','商品额 / 订单应收','结算 / 财务应收','结果','操作']} rows={d.rows.map(r=>[
        cell(r.order_no,r.web_order_nos.join('、')),cell(r.customer,r.ordered_at),cell(money(r.sale_cents),money(r.due_cents)),
        cell(money(r.settlement_cents),money(r.receivable_cents)),
        cell(<Tag tone={r.status==='matched'?'green':r.status==='missing'?'gray':'amber'}>{statuses[r.status]}</Tag>,
          r.status==='difference'?r.reason+' '+money(r.difference_cents||r.settlement_difference_cents):r.reason),
        <Button kind="link" onClick={()=>select(r)}>核对明细</Button>
      ])}/>
      <Page {...d} set={offset=>change({offset})}/>
    </>}</Read>
    {detail&&<Drawer title={detail.order_no} subtitle={detail.reason} className="la-drawer" onClose={()=>select(null)}
      footer={<><Button onClick={()=>select(null)}>返回列表</Button><Button kind="primary" onClick={()=>go({page:'trade',view:'orders',q:detail.order_no})}>查看销售单</Button></>}>
      <dl>{[['客户',detail.customer],['公司',detail.company],['网店订单号',detail.web_order_nos.join('、')],
        [detail.due_source?'订单应收 · '+detail.due_source:'订单应收',money(detail.due_cents)],['结算单号',detail.settlement_nos.join('、')],['结算金额',money(detail.settlement_cents)],
        ['财务单号',detail.bill_nos.join('、')],['财务应收',money(detail.receivable_cents)],['结算减订单',money(detail.settlement_difference_cents)],
        ['财务减订单',money(detail.difference_cents)]].map(([k,v])=><div key={k}><dt>{k}</dt><dd>{v||'—'}</dd></div>)}</dl>
      <p className="sub">只按单号关联。缺少应收时不以商品金额代替，合并结算需核对分配依据。</p>
    </Drawer>}
  </section>
}

// The source document and the cash ledger are separate. A matching order
// suggests an identity only. Never create a bank reference or infer a receipt.
function OtherOrders({historic,go}){
 const [offset,move]=useState(0)
 const req=useRead('/api/local-match?'+new URLSearchParams({limit:10,offset,...(historic?{history:1}:{})}))
 return <Read req={req}>{d=><>
  <p className="la-note">{historic?'历史':'近期'}快照 · 全部状态 {number(d.total)} 单，包含未完成和已取消状态。仅供查单，不计入进款。
    {d.prepared_at&&<small> 后台计算 {d.prepared_at}</small>}</p>
  <Table cols={['吉客云 / 网店单号','客户 / 下单日期','订单应收','结算 / 核对说明']}
    empty="当前订单快照没有可核对的原单。请检查吉客云销售单采集范围。"
    rows={d.rows.map(r=>[
      cell(historic?r.order_no:<Button kind="link" onClick={()=>go({page:'trade',view:'orders',q:r.order_no})}>{r.order_no}</Button>,r.web_order_nos.join('、')),
      cell(r.customer||'客户待核',r.ordered_at?.slice(0,10)),
      isAmount(r.due_cents)?money(r.due_cents):'未取得',
      cell(r.settlement_nos.join('、')||statuses[r.status],r.reason)
    ])}/>
  <Page {...d} set={move}/>
 </>}</Read>
}

function OrderEvidence({feature,session,go,openFeature,edit,records=[],saving=false,initialKeyword=''}){
 const [archived,archive]=useState(false),[showAll,reveal]=useState(false)
 const historic=!!session?.historyAccess&&archived
 const [term,type]=useState(initialKeyword)
 const [query,set]=useState({keyword:initialKeyword,status:'all',offset:0})
 const [daily,summary]=useState(feature==='往来流水'),[dayOffset,jump]=useState(0)
 const req=useRead('/api/local-match?'+new URLSearchParams({scope:'receiving',limit:10,...(historic?{history:1}:{}),...Object.fromEntries(Object.entries(query).filter(([,v])=>v!==undefined))}),{auto:true})
 const change=patch=>{reveal(false);set(prev=>({...prev,offset:0,...patch}));jump(0)}
 const relevant=useMemo(()=>{
   const out=new Map(),remaining=balancesFor(records)
   for(const r of records){
     if(!r.order||!['income','receipt'].includes(r.kind))continue
     if(!out.has(r.order))out.set(r.order,{income:[],receipt:[]})
     out.get(r.order)[r.kind].push(r.kind==='income'?{...r,left:remaining(r)}:r)
   }
   return out
 },[records])
 function open(row,available){
   if(available)edit({kind:'receipt',sourceId:available.id,order:row.order_no,brand:available.brand||row.brand,category:'销售回款'})
   else edit({kind:'income',party:row.customer||'',order:row.order_no,brand:row.brand,day:'',
     note:row.web_order_nos.length===1?'网店订单 '+row.web_order_nos[0]:''})
 }
 const drill=day=>{summary(false);change({day,status:'all'})}
 const reset=()=>{reveal(false);type('');set({keyword:'',status:'all',offset:0});jump(0)}
 const journal=feature==='往来流水'
 const title=journal?'按日核对原单':feature==='财务结算'?'结算关联核对':feature==='收款单'?'查单匹配收款':feature==='进款单'?'按订单登记进款':'查找进款对应订单'
 return <section className="panel la-panel la-source">
  {heading(title,'仅列已完成且应收为正的订单。订单应收不代表实际到账或欠款。',<Button kind="link" onClick={()=>openFeature('订单对账')}>订单对账</Button>)}
  <div className="la-bar">
   {session?.historyAccess&&<Button kind="soft" onClick={()=>{archive(!historic);change({day:undefined,status:'all',keyword:term.trim()})}}>{historic?'返回近期原单':'查历史原单'}</Button>}
   <input type="search" aria-label="查订单凭证" placeholder="客户、品牌、双单号或结算单号" maxLength={120} value={term}
    onChange={e=>{type(e.target.value);if(!e.target.value)change({keyword:''})}}
    onKeyDown={e=>{if(e.key==='Enter'&&!e.nativeEvent.isComposing){e.preventDefault();change({keyword:term.trim()})}}}/>
   <Button kind="soft" onClick={()=>change({keyword:term.trim()})}>查订单</Button>
   {!daily&&<select aria-label="订单凭证状态" value={query.status} onChange={e=>change({status:e.target.value})}>
    {Object.entries(statuses).map(([key,label])=><option key={key} value={key}>{key==='all'?'全部凭证状态':label}</option>)}
   </select>}
   <Button onClick={()=>{summary(!daily);change({day:undefined,status:'all'})}}>{daily?'按单查看':'按下单日汇总'}</Button>
   {(term||query.status!=='all'||query.day)&&<Button kind="link" onClick={reset}>清除筛选</Button>}
  </div>
  <Read req={req}>{d=>{
   const s=d.receiving
   if(!s)return <p className="la-note">未取得吉客云订单凭证明细，请通过「订单对账」查看订单和结算来源。</p>
   const unfiltered=!query.day&&!query.keyword&&query.status==='all'
   const showOther=unfiltered&&s.positive===0
   const missing=s.unknown>0?number(s.unknown)+' 单缺订单级应收金额，请补采吉客云销售单的应收金额。':''
   const empty=showOther
     ?!s.completed?'当前快照没有已完成订单，未完成或取消的订单不计入进款。':missing+(s.zero?number(s.zero)+' 单应收为零。':'')
     :'当前筛选没有匹配的正数应收订单。请调整凭证状态、日期或关键词。'
   const latest=!query.day&&!query.keyword&&query.status==='all'&&s.last_order_day
   return <>
    <div className="la-proof-scope">
      <span>{query.day?'下单日 '+query.day:(!historic&&session?.full_suite?'修改时间 ':'下单日 ')+d.start.slice(0,10)+' 至 '+d.end.slice(0,10)}</span>
      <span>吉客云{historic?'历史':'近期'}快照 {d.observed_at?.slice(0,16)||'时间未提供'}</span>
      {d.prepared_at&&<small>后台计算 {d.prepared_at}</small>}
      {historic&&<span>历史原单只读</span>}
      {query.status!=='all'&&<span>汇总含全部凭证状态</span>}
    </div>
    {latest&&latest.day!==s.last_positive_day&&<p className="la-note la-last-day">{latest.day} 下单 {number(latest.total)} 单，已完成 {number(latest.completed)} 单。
     {s.last_positive_day?'符合条件的订单中，最近一笔下单于 '+s.last_positive_day+'。':'暂无符合条件且下单日明确的订单。'}</p>}
    <Metrics items={[['已完成订单',number(s.completed)+' 单'],['应收为正',number(s.positive)+' 单'],['原单应收参考',s.positive?money(s.due_cents):s.unknown?'待核实':'无正数金额'],['关联结算单',number(s.linked)+' 单']]}/>
    <details className="la-origin"><summary>未计入金额的订单和单据来源</summary>
     {d.coverage&&<div>快照覆盖 {d.coverage.days}/{d.coverage.expected} 天 · 下单日 {d.start.slice(0,10)} 至 {d.end.slice(0,10)}</div>}
     <div>待核金额 {number(s.unknown)} 单 · 零金额 {number(s.zero)} 单 · 正数订单中 {number(s.with_customer)} 单有客户名称</div>
     {['sales','settlement','customer_balance'].map(k=>{
        const src=d.sources[k]
        return <div key={k}><b>{origins[k]}</b> {src.sync_error?'采集或校验未完成':src.origin!=='local'||src.total==null?'未取得原件':number(src.total)+' 条'}
          {src.start&&' · '+src.start.slice(0,10)+' 至 '+src.end.slice(0,10)}{src.state==='stale'?' · 已过期':''}</div>
     })}
     <Button kind="link" onClick={()=>go({page:'finance',view:'receive'})}>查看财务单与客户余额</Button>
    </details>
    {s.positive===0?<div className="la-empty" role="status">
      {empty}
      {showOther?<Button kind="link" aria-expanded={showAll} onClick={()=>reveal(!showAll)}>{showAll?'收起原单':'查看全部状态原单'}</Button>:
       <Button kind="link" onClick={reset}>查看全部正数应收</Button>}
    </div>:daily?<><Table cols={['下单日','正数应收订单','订单应收参考','关联结算','明细']} empty="未查到符合条件的正数应收原单。"
     rows={s.days.slice(dayOffset,dayOffset+10).map(r=>[r.day||'下单日待核',number(r.positive),money(r.due_cents),number(r.linked)+' 单',
      r.day?<Button kind="link" onClick={()=>drill(r.day)}>查看当日</Button>:'—'])}/>
     <Page offset={dayOffset} limit={10} total={s.days.length} set={jump}/></>:
    <><Table cols={['吉客云 / 网店单号','客户 / 商品','订单应收参考','结算 / 凭证','操作']} empty="没有匹配的正数应收订单。请检查订单状态、日期或搜索条件。"
      rows={d.rows.map(r=>{
       const links=historic?undefined:relevant.get(r.order_no)
       const available=links?.income.find(a=>a.left>0&&(!r.customer||r.customer===a.party))
       const actionable=!historic&&edit&&!req.stale&&(!links?.income.length||available)
       return [cell(historic?r.order_no:<Button kind="link" onClick={()=>go({page:'trade',view:'orders',q:r.order_no})}>{r.order_no}</Button>,r.web_order_nos.join('、')),
        cell(r.customer||'客户待核',[r.brand,r.product,r.lines>1?r.lines+' 行':''].filter(Boolean).join(' · ')),
        cell(money(r.due_cents),[r.ordered_at?.slice(0,10),r.due_source].filter(Boolean).join(' · ')),
        cell(r.settlement_nos.join('、')||statuses[r.status],r.bill_nos.join('、')||r.reason),
        <div key={r.order_no}>
         {links&&<small>进款草稿 {links.income.length} · 收款草稿 {links.receipt.length}</small>}
         {actionable?<Button kind="soft" disabled={saving||!!req.loading} onClick={()=>open(r,available)}>{available?'分配进款':'凭流水登记'}</Button>:
          historic?'只读':<Button kind="link" onClick={()=>go({page:'trade',view:'orders',q:r.order_no})}>查看原单</Button>}
        </div>]
      })}/>
     <Page {...d} set={offset=>change({offset})}/></>}
    {showOther&&showAll&&<OtherOrders {...{historic,go}}/>}
   </>
  }}</Read>
 </section>
}

function Settlements({openFeature,go,session}){
  const [q,set]=useState({offset:0})
  const req=useRead('/api/trade/orders?'+new URLSearchParams({source:'jackyun',view:'settlement',...q}),{auto:true})
  return <><section className="panel la-panel">
    {heading('财务结算','按结算单整单展示，合并订单仅计一次。',<Button onClick={()=>openFeature('订单对账')}>订单对账</Button>)}
    <Search placeholder="输入完整吉客云订单编号" submit={v=>set(v?{order_no:v,offset:0}:{offset:0})}/>
    <Read req={req}>{d=><>
      <p className="la-note">{d.start?d.start+' 至 '+d.end+' · '+number(d.total)+' 张':'暂无系统内结算快照'}{d.state==='stale'?' · 已过期':''}{d.sync_error?' · 数据未能核验':''}</p>
      {d.total>0&&<Table cols={['结算单 / 创建时间','关联订单','审核状态 / 审核时间','结算时间','整单金额']} rows={d.rows.map(r=>[
        cell(r.settle_no,r.created_at),r.order_nos.length?r.order_nos.map(n=><Button key={n} kind="link" onClick={()=>go({page:'trade',view:'orders',q:n})}>{n}</Button>):'未关联',
        cell(r.status,r.audited_at),r.settled_at||'—',money(r.amount_cents)
      ])} empty="该范围未查到结算单，无法据此判断已结清。"/>}
      {!d.total&&<p className="la-note">未取得匹配的结算单，可在下方按双单号核对订单。</p>}
      <Page {...d} set={offset=>set({...q,offset})}/>
    </>}</Read>
  </section>
  <OrderEvidence key={q.order_no||''} feature="财务结算" initialKeyword={q.order_no||''} {...{openFeature,go,session}}/></>
}

function AR({go}){
  const [q,set]=useState({offset:0,q:'',filter:'all',client:'',brand:''})
  const change=next=>set({...q,offset:0,...next})
  const req=useRead('/api/collection-desk?'+new URLSearchParams(q),{auto:true})
  return <section className="panel la-panel">
    {heading('应收报告','仅汇总可催收的已确认余额，待核与超收单独处理。',<Button kind="primary" onClick={()=>desk(go,'unpaid')}>催款与核销</Button>)}
    <Search placeholder="客户、品牌或应收单号" submit={q=>change({q})}/>
    <Read req={req}>{d=><>
      <div className="la-bar">
        <select aria-label="应收状态" value={q.filter} onChange={e=>change({filter:e.target.value})}>
          {Object.entries({all:'全部状态',open:'可催收',late:'已逾期',pending:'待核实',closed:'已收齐 / 核销'}).map(([k,v])=><option key={k} value={k}>{v}</option>)}
        </select>
        {['client','brand'].map(k=><select key={k} aria-label={k==='client'?'客户':'品牌'} value={q[k]}
          onChange={e=>change({...(k==='client'?{brand:''}:{}),[k]:e.target.value})}>
          <option value="">{k==='client'?'全部客户':'全部品牌'}</option>{d[k+'s'].map(v=><option key={v}>{v}</option>)}
        </select>)}
      </div>
      {(d.total>0||d.pending>0)?<Metrics items={[['匹配单据',number(d.total)],['可催未收',d.total?money(sum(d.groups.map(g=>g.amount))):'暂无已确认应收'],['已逾期',d.total?money(sum(d.groups.map(g=>g.late))):'待核实'],['待确认 / 复核',number(d.pending)]]}/>:
        <p className="la-note">当前范围无已确认应收凭证，不能据此判断实际欠款或逾期为零。</p>}
      <Table cols={['客户 / 品牌','应收单 / 来源','负责人','到期日','未收','状态']} empty="没有匹配的应收凭证。订单核价后，请先在销售单中确认应收。"
        rows={d.rows.map(r=>[cell(r.client,r.brand),cell(r.bill,r.origin),r.owner||'待认领',r.due||'未设账期',money(r.balance),
          <Button kind="link" onClick={()=>go({desk:'collection-desk',initialBill:'应收单号='+r.bill})}>{r.status}</Button>])}/>
      <Page {...d} set={offset=>change({offset})}/>
    </>}</Read>
  </section>
}

function Profit({session,go,records}){
  const [q,set]=useState({start:session.today.slice(0,7)+'-01',end:session.today,segment:0,q:''})
  const valid=q.start&&q.end&&q.start<=q.end&&q.end<=session.today
  const req=useRead(valid?'/api/sales-desk?'+new URLSearchParams({view:'report',...q}):null,{auto:true})
  const change=next=>set({...q,segment:0,...next})
  const fees=records.filter(r=>r.kind==='expense'&&r.day>=q.start&&r.day<=q.end)
  return <section className="panel la-panel">
    {heading('利润报表','按下单日展示已核价明细。预计毛利扣除供货、运费、包装、其他成本和平台手续费。',<Button onClick={()=>go({page:'trade',view:'pricing'})}>查看核价</Button>)}
    <div className="la-bar">
      <DateRange label="下单日期" start={q.start} end={q.end} max={session.today} allowClear={false}
        onApply={(start,end)=>change({start,end})}/>
      <Search placeholder="客户、订单或商品" submit={q=>change({q})}/>
    </div>
    {!valid?<p role="alert">请选择有效日期范围。</p>:<Read req={req}>{d=>{
      const rows=d.rows.filter(r=>!r.hold), known=rows.filter(r=>isAmount(r.margin))
      return <>
        <Metrics items={[['本批已核净额',rows.length?money(d.summary.net):'暂无已核价明细'],['本批供货额',rows.some(r=>isAmount(r.supply_total))?money(d.summary.supply_total):'尚无可核供货额'],['可计算行预计毛利',known.length?money(sum(known.map(r=>r.margin))):'暂不可计算'],['缺成本或有售后',number(rows.length-known.length)+' 行']]}/>
        <p className="la-note">本批排除 {d.held} 行待复核记录。同期费用草稿 {fees.length} 笔 · {money(sum(fees.map(r=>r.amount)))}，尚未计入毛利。</p>
        <Table cols={['订单 / 客户','净销售','供货额','手续费','预计毛利']} rows={rows.map(r=>[cell(r.source.order_no,r.client),money(r.net),money(r.supply_total),money(r.fee),money(r.margin)])}
          empty="本批尚无可计算的核价明细。请核对订单价格和成本。"/>
        <Page offset={q.segment*d.batch_size} limit={d.batch_size} total={d.matched} set={n=>change({segment:n/d.batch_size})}/>
      </>
    }}</Read>}
  </section>
}

function adAmount(cents){
  return sum(cents.filter(isAmount))
}
function Advertising({edit,go,saving}){
  const [q,filter]=useState('')
  const [offset,move]=useState(0)
  const req=useRead('/api/local-brand-spend')
  return <section className="panel la-panel">
    {heading('广告发票结算中心','从已报消耗选中付款主体，再按对账结果填写开票金额。',<Button onClick={()=>go({page:'ads',view:'brands'})}>查看品牌日耗</Button>)}
    <Read req={req}>{d=>{
      if(d.state!=='ready')return <p className="la-note">{d.state==='invalid'?'品牌日耗合计校验失败。':'尚无品牌日耗明细。'}可凭核准的对账单手动建草稿。</p>
      const rows=d.rows.filter(r=>search(q,r.brand,r.payer))
      return <>
        <div className="la-bar"><input type="search" placeholder="付款主体或品牌" aria-label="查找付款主体或品牌" value={q} onChange={e=>{filter(e.target.value);move(0)}}/>
          <span>{d.days[0]} 至 {d.days.at(-1)} · 已报 {d.days.length} 天</span></div>
        <Table cols={['付款主体','品牌','有金额天数','已报消耗','操作']} rows={rows.slice(offset,offset+10).map(r=>[
          r.payer,r.brand,r.cents.filter(isAmount).length,money(adAmount(r.cents)),
          <Button kind="link" disabled={saving} onClick={()=>edit({kind:'adInvoice',party:r.payer,brand:r.brand,
            note:d.days[0]+' 至 '+d.days.at(-1)+'，已报消耗 '+money(adAmount(r.cents))})}>拟开票</Button>
        ])}/>
        <Page {...{offset,total:rows.length,limit:10,set:move}}/>
      </>
    }}</Read>
  </section>
}

const categories={expense:['运费','包装','平台手续费','广告','办公','其他'],adInvoice:['普票','专票'],income:['银行转账','平台打款','其他'],receipt:['销售回款','广告回款','客户预存','其他']}
const fields=['party','day','ref','order','category','note','brand','sourceId']
const clean=value=>String(value||'').trim()
function balancesFor(records){
  const used=new Map()
  for(const r of records){
    if(r.kind==='receipt')used.set(r.sourceId,(used.get(r.sourceId)??0)+r.amount)
  }
  return record=>record.amount-(used.get(record.id)??0)
}
function validBook(rows){
  return Array.isArray(rows)&&rows.every(r=>r&&Object.hasOwn(kinds,r.kind)&&isAmount(r.amount)&&r.amount>0&&
    typeof r.id==='string'&&fields.every(k=>typeof r[k]==='string'))
}

export function draftRecord(input,records,today,id){
  const r={kind:input.kind,id,...Object.fromEntries(fields.map(k=>[k,clean(input[k])]))}
  if(!categories[r.kind]?.includes(r.category)||!r.party||!r.ref||!/^\d{4}-\d\d-\d\d$/.test(r.day)||r.day>today||
    !Number.isFinite(Date.parse(r.day))||new Date(r.day).toISOString().slice(0,10)!==r.day)throw Error('请核对日期、主体、类别和单号。')
  const raw=clean(input.amount)
  if(!/^\d{1,11}(\.\d{1,2})?$/.test(raw))throw Error('请填写正数金额，最多两位小数。')
  const [yuan,fen='']=raw.split('.')
  r.amount=Number(yuan)*100+Number(fen.padEnd(2,'0'))
  if(r.amount<=0)throw Error('金额须大于零。')
  const others=records.filter(x=>x.id!==r.id)
  if(others.some(x=>x.kind===r.kind&&x.ref.toLowerCase()===r.ref.toLowerCase()))throw Error('同类草稿已有这个单号，请检查是否重复。')
  if(r.kind==='receipt'){
    const src=others.find(x=>x.id===r.sourceId&&x.kind==='income')
    if(!src||src.party!==r.party||src.day>r.day)throw Error('请核对进款来源、付款主体和日期。')
    if(balancesFor(others)(src)<r.amount)throw Error('金额超过该笔进款的可分配额。')
    if(!r.order)throw Error('请填写应收单号或业务单号。')
  }else r.sourceId=''
  if(r.kind==='income'&&others.some(x=>x.sourceId===r.id))throw Error('该进款已关联收款草稿，请先撤销关联草稿。')
  return r
}

function Editor({draft,records,close,save,today,saving}){
  const [err,fail]=useState('')
  const [source,pick]=useState(draft.sourceId||'')
  const {kind}=draft
  const receipt=kind==='receipt',invoice=kind==='adInvoice'
  const available=useMemo(()=>records.filter(r=>r.id!==draft.id),[records,draft.id])
  const remaining=useMemo(()=>balancesFor(available),[available])
  const candidates=available.filter(r=>r.kind==='income'&&remaining(r)>0)
  const selected=candidates.find(r=>r.id===source)
  const amount=selected&&source!==draft.sourceId?remaining(selected):draft.amount??(selected&&remaining(selected))
  async function submit(e){
    e.preventDefault()
    if(saving)return
    fail('')
    try{
      const raw=Object.fromEntries(new FormData(e.currentTarget))
      await save(draftRecord({...raw,kind},records,today,draft.id||crypto.randomUUID()))
    }catch(error){fail(error.message||'草稿未保存，请重试。')}
  }
  return <Drawer className="la-drawer" title={kinds[kind]+'草稿'} subtitle="保存至系统独立账套，未过账。" onClose={close}>
    <form className="la-editor" onSubmit={submit} aria-busy={saving}>
      <fieldset disabled={saving} style={{display:'contents'}}>
      {kind==='income'&&draft.order&&<p className="la-origin">已带入订单资料，请按银行或平台凭证核对实际付款主体、到账日期和金额。</p>}
      {receipt&&<label>进款来源<select required name="sourceId" value={source} onChange={e=>pick(e.target.value)}>
        <option value="">请选择进款流水</option>{candidates.map(r=><option key={r.id} value={r.id}>{r.ref} · {r.party} · 可分配 {money(remaining(r))}</option>)}
      </select></label>}
      <label>{kind==='expense'?'收款方':'付款主体'}<input key={source} required name="party" maxLength={100} readOnly={receipt} defaultValue={selected?.party||draft.party||''}/></label>
      <label>{kind==='income'?'到账日期':'业务日期'}<input type="date" required name="day" defaultValue={draft.day??today} max={today} min={selected?.day}/></label>
      <label>{kind==='income'?'进款流水号':invoice?'对账单号':kind==='expense'?'费用凭证号':'收款单号'}<input required name="ref" maxLength={80} defaultValue={draft.ref}/></label>
      <label>{invoice?'发票类型':'类别'}<select name="category" defaultValue={draft.category}>{categories[kind].map(k=><option key={k}>{k}</option>)}</select></label>
      <label>{invoice?'核准开票金额':'金额'}（元）<input key={source} name="amount" inputMode="decimal" required placeholder="0.00" defaultValue={isAmount(amount)?(amount/100).toFixed(2):''}/></label>
      <label>{receipt?'应收单号或业务单号':'关联业务单号（选填）'}<input key={source} name="order" required={receipt} maxLength={120}
        defaultValue={receipt&&source!==draft.sourceId?selected?.order||'':draft.order||selected?.order||''}/></label>
      <label>品牌（选填）<input key={source} name="brand" maxLength={80}
        defaultValue={receipt&&source!==draft.sourceId?selected?.brand||'':draft.brand||selected?.brand||''}/></label>
      <label>备注（选填）<input name="note" maxLength={160} defaultValue={draft.note}/></label>
      {err&&<p role="alert">{err}</p>}
      <div className="la-bar"><Button onClick={close}>取消</Button><Button type="submit" kind="primary" disabled={saving}>{saving?'保存中…':'保存草稿'}</Button></div>
      </fieldset>
    </form>
  </Drawer>
}

function Posted({go,openFeature}){
  const [q,set]=useState({offset:0,q:'',settlement:''})
  const req=useRead('/api/collection-desk?'+new URLSearchParams(q),{auto:true})
  return <section className="panel la-panel">
    {heading('应收与回款流水','按应收单分页，展开查每笔凭证。已确认收款与系统草稿分列。',<Button onClick={()=>openFeature('资金报表')}>按日查收支</Button>)}
    <div className="la-bar">
      <Search placeholder="客户、品牌或应收单号" submit={term=>set({...q,q:term,offset:0})}/>
      <select value={q.settlement} aria-label="按核销情况筛选" onChange={e=>set({...q,offset:0,settlement:e.target.value})}>
        <option value="">全部状态</option><option value="partial">部分核销</option><option value="paid">已核销</option>
      </select>
    </div>
    <Read req={req}>{d=><>
      {d.total>0?<Table cols={['应收单 / 客户','收款','退回','净收','凭证明细']} rows={d.rows.map(r=>{
        const proof=[...(r.proofs||[]),...(r.returns||[]).map(p=>({...p,amount:-p.amount}))]
        return [cell(r.bill,r.client),money(r.gross_received),money(r.returned),money(r.received),
          <details className="la-proofs"><summary>{proof.length} 笔 · {r.status}</summary>
            {proof.map(p=><p key={p.ref}>{p.paid_on} · {money(p.amount)}<small>{p.ref}{p.original?' · 退回 '+p.original:''}</small></p>)}
            <Button kind="link" onClick={()=>go({desk:'collection-desk',initialBill:'应收单号='+r.bill})}>查看应收单</Button>
          </details>]
      })} empty="当前范围暂无应收记录。"/>:<p className="la-note">当前范围未登记应收凭证。下方订单参考不计入实收和已核销。</p>}
      <Page {...d} set={offset=>set({...q,offset})}/>
    </>}</Read>
  </section>
}

function exportDrafts(title,rows,records){
  const refs=new Map(records.map(r=>[r.id,r.ref]))
  const header=['状态','单据类型','业务日期','往来主体','品牌','单号','类别','金额（元）','进款流水号','关联业务单号','备注']
  const data=rows.map(r=>['未过账草稿',kinds[r.kind],r.day,r.party,r.brand,r.ref,r.category,(r.amount/100).toFixed(2),
    refs.get(r.sourceId)||'',r.order,r.note])
  const quote=value=>{
    const text=String(value).replace(/[\r\n\t]/g,' ')
    return '"'+(/^\s*[=+@-]/.test(text)?"'":'')+text.replaceAll('"','""')+'"'
  }
  const csv='\uFEFF'+[header,...data].map(row=>row.map(quote).join(',')).join('\r\n')
  const url=URL.createObjectURL(new Blob([csv],{type:'text/csv;charset=utf-8'}))
  const link=document.createElement('a')
  link.href=url
  link.download=title+'-未过账.csv'
  link.click()
  setTimeout(()=>URL.revokeObjectURL(url),30000)
}

function Book({feature,session,openFeature,records,store,saving,go}){
  const lock=useRef(false)
  const [draft,edit]=useState(null)
  const [notice,say]=useState('')
  const [q,filter]=useState('')
  const [offset,jump]=useState(0)
  const [type,choose]=useState('')
  const income=useMemo(()=>records.filter(x=>x.kind==='income'),[records])
  const incomeById=useMemo(()=>new Map(income.map(r=>[r.id,r])),[income])
  const remaining=useMemo(()=>balancesFor(records),[records])
  const pool=feature==='进款池',journal=feature==='往来流水'
  const outgoing=!pool&&!journal&&!['进款单','收款单'].includes(feature)
  const [mode,setMode]=useState(null)
  const key=pool?'income':journal?type:kindsByPage[feature]
  const choices=income.filter(r=>remaining(r)>0)
  const rows=(pool?choices:records).filter(x=>(!key||x.kind===key)&&search(q,x.party,x.ref,x.order,x.brand,x.note))
  const hasDrafts=(pool?choices:records).some(x=>!key||x.kind===key)
  const preview=!outgoing&&(mode==='source'||(!mode&&!hasDrafts))
  const title=key==='adInvoice'?'广告发票草稿':feature
  async function update(next,message){
    if(lock.current||saving)return
    lock.current=true
    say('')
    try{
      await store(next)
      jump(0);filter('');choose('');edit(null);setMode('draft')
      say(message)
    }finally{lock.current=false}
  }
  function save(item){
    return update([item,...records.filter(r=>r.id!==item.id)],kinds[item.kind]+' '+item.ref+(session.full_suite?' 已保存至当前账套。':' 已保存至本机。'))
  }
  async function remove(item){
    if(lock.current||saving||!window.confirm('从系统独立账套撤销草稿 '+item.ref+'？'))return
    try{await update(records.filter(r=>r.id!==item.id),'已撤销草稿。')}
    catch(e){say(e.message||'撤销失败，请重试。')}
  }
  const hint=preview?(journal?'按下单日查看原单，实际到账请查收付记录。':pool?'先找订单，再按到账凭证登记进款。':'对照到账凭证登记。草稿不会过账或回写吉客云。'):'草稿单独保存，未过账，不核销、不开票，也不回写吉客云。'
  const take=r=>edit({kind:'receipt',sourceId:r.id,order:r.order,brand:r.brand})
  const create=key==='receipt'&&!choices.length?'income':key
  return <>
    {key==='adInvoice'&&!journal&&<Advertising edit={edit} go={go} saving={saving}/>}

    <section className="panel la-panel la-register">
      {heading(title,hint,journal?<Button onClick={()=>openFeature('进款池')}>进款池</Button>:
        <Button kind="primary" disabled={saving} onClick={()=>edit({kind:create})}>{create!==key?'先登记进款':'新建'+kinds[key]}</Button>)}
      {!outgoing&&<div className="la-counts">
        <button type="button" aria-pressed={preview} onClick={()=>setMode('source')}>吉客云原单核对</button>
        <button type="button" aria-pressed={!preview} onClick={()=>setMode('draft')}>{journal?'收付草稿':pool?'待分配进款':session.full_suite?'账套草稿':'本机草稿'} <strong>{(pool?choices:records).filter(r=>!key||r.kind===key).length}</strong></button>
        <Button kind="link" onClick={()=>desk(go,'unpaid')}>核销应收</Button>
        <Button kind="link" onClick={()=>go({page:'finance',view:'funds'})}>客户资金</Button>
      </div>}
      {notice&&<p className="la-note" role="status">{notice}</p>}
      {!preview&&<>
      {(pool||key==='income'||key==='receipt')&&!journal&&<>
        <Metrics items={[['进款草稿合计',money(sum(income.map(r=>r.amount)))],['已分配至收款草稿',money(sum(income.map(r=>r.amount-remaining(r))))],
          ['剩余可分配',money(sum(income.map(r=>remaining(r))))]]}/>
        <div className="la-bar">{['进款池','进款单','收款单'].filter(v=>v!==feature).map(v=><Button key={v} onClick={()=>openFeature(v)}>{v}</Button>)}
        </div>
      </>}
      <div className="la-bar">
        <input type="search" aria-label="筛选草稿" placeholder="查主体、单号、品牌、备注" value={q} onChange={e=>{filter(e.target.value);jump(0)}}/>
        {journal&&<select aria-label="单据类别" value={type} onChange={e=>{choose(e.target.value);jump(0)}}>
          <option value="">全部单据</option>{Object.entries(kinds).map(([k,v])=><option key={k} value={k}>{v}</option>)}</select>}
        <span>{rows.length} 笔{key?' · '+money(sum(rows.map(r=>pool?remaining(r):r.amount))):' · 进款与收款关联展示，不重复汇总'}</span>
        {!pool&&rows.length>0&&<Button kind="link" onClick={()=>exportDrafts(title,rows,records)}>导出筛选草稿</Button>}
      </div>
      <Table cols={['单号 / 日期','主体 / 品牌','类型 / 分类','草稿金额','关联或余额','操作']}
        empty={q?'没有符合筛选的草稿。':pool?'暂无待分配进款。登记流水后，可分笔生成收款单。':key==='receipt'?'先登记进款，再按应收单号分配到账金额。':'尚无'+title+'记录。'}
        rows={rows.slice(offset,offset+25).map(r=>{
          const source=incomeById.get(r.sourceId)
          const locked=r.kind==='income'&&remaining(r)<r.amount
          return [cell(r.ref,r.day),cell(r.party,r.brand),cell(kinds[r.kind],r.category),money(r.amount),
            r.kind==='income'?cell('可分配 '+money(remaining(r)),r.order||r.note):cell(r.order||r.note,source?.ref||r.note),
            <div className="la-actions">
              {r.kind==='income'&&remaining(r)>0&&<Button kind="soft" disabled={saving} onClick={()=>take(r)}>认领收款</Button>}
              {locked?<Button kind="link" onClick={()=>openFeature('收款单')}>查看收款</Button>:<>
                <Button kind="link" disabled={saving} onClick={()=>edit(r)}>编辑</Button><Button kind="link" disabled={saving} onClick={()=>remove(r)}>撤销</Button></>}
            </div>]
        })}/>
      <Page offset={offset} total={rows.length} set={jump}/>
      </>}
      {draft&&<Editor draft={draft} records={records} close={()=>{if(!saving&&!lock.current)edit(null)}} saving={saving} save={save} today={session.today}/>}
    </section>
    {(journal||key==='receipt')&&<Posted go={go} openFeature={openFeature}/>}
    {preview&&<OrderEvidence {...{feature,session,go,openFeature,records,saving}} edit={journal?null:edit}/>}
  </>
}

function Ledger(props){
  const {rows:records,save:store,loading,error,saving}=useLocalBook('accounts')
  if(loading)return <p role="status">正在读取系统财务草稿…</p>
  if(error||!validBook(records)){
    if([401,403].includes(error?.status))return <p role="alert">无权读取财务草稿，请确认登录身份和财务权限。</p>
    const canReadOrders=props.session.full_suite&&props.session.desk_access?.includes('/api/collection-desk')&&
      ['进款池','进款单','收款单','往来流水'].includes(props.feature)
    return <><p role="alert">系统财务草稿读取失败，已暂停编辑。请重新打开该模块再试。</p>
      {canReadOrders&&<OrderEvidence {...props}/>}</>
  }
  return props.feature==='利润报表'?<Profit {...props} records={records}/>:
    <Book {...props} records={records} store={store} saving={saving}/>
}

function Screen(props){
  const {session,feature,go}=props
  if(feature==='订单对账')return <Match {...props}/>
  if(feature==='财务结算')return <Settlements {...props}/>
  if(feature==='应收报告')return <AR {...props}/>
  if(feature==='业绩报表')return <SalesPerformance session={session} openDesk={(desk,options)=>go({desk,...options})}/>
  if(Object.hasOwn(kindsByPage,feature)||['进款池','往来流水','利润报表'].includes(feature))return <Ledger {...props}/>
  return <Button onClick={()=>props.openFeature('订单对账')}>返回订单对账</Button>
}

export default function LocalAccounts({feature,openFeature,go,data}){
  const session=data?.session
  if(session?.role!=='admin'||(!session.full_suite&&session.localContext!=='acceptance')||session.ad_scoped||session.ai_reader||session.modules!=null)return <p role="alert">仅限有财务权限的工作台管理员查看。</p>
  return <div className="la-root"><Screen key={session.username+':'+feature} {...{session,feature,openFeature,go}}/></div>
}
