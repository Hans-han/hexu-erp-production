import Grid from './ReportGrid.jsx'
import SmartSelect from './SmartSelect.jsx'
import DateRange from './DateRange.jsx'
import SalesAttributionCharts from './SalesAttributionCharts.jsx'
import SalesOwnerReview from './SalesOwnerReview.jsx'
import {useLocalBook} from './localBook.js'
import React,{useMemo,useState} from 'react'
import {amountStatus,ratioStatus,activityGoalIssue} from './localStatsValues.js'
import {Button,money,number} from './ui.jsx'
import {useRead} from './liveApi.js'
import {completedSales} from './liveFinance.js'
import {usesOrderCalendar} from './liveTrade.js'
import './localStats.css'

const dims={client:'客户',brand:'品牌',owner:'销售',platform:'平台',sku:'商品 / SKU',day:'下单日',warehouse:'仓库',status:'订单状态'}
const fields={sale:'商品销售金额',orders:'订单数',qty:'下单件数',lines:'明细行',net:'已核价净额',priced:'已核价行',gift:'赠品件数'}
const types={sale:'money',net:'money'}
const fmt=(value,key,row)=>value==null?amountStatus(row,key):types[key]?money(value):number(value)
const compact=q=>Object.fromEntries(Object.entries(q).filter(([,v])=>v!==''))
function calculate(r,formula){
 const {a,b,percent}=formula
 const why=ratioStatus(r,formula)
 if(why)return why
 const value=(types[a]?r[a]/100:r[a])/(types[b]?r[b]/100:r[b])
 return (percent?value*100:value).toLocaleString('zh-CN',{maximumFractionDigits:2})+(percent?'%':'')
}
function Download({name,headers,rows,mapRow}){
 function download(){
  const quote=x=>{
   const t=String(x??'')
   const safe=typeof x==='string'&&(/^[\s]*[=+@-]/.test(t)||/^0\d|^\d{12}/.test(t))?"'"+t:t
   return '"'+safe.replaceAll('"','""')+'"'
  }
  const content=[headers,...(mapRow?rows.map(mapRow):rows)].map(r=>r.map(quote).join(',')).join('\r\n')
  const url=URL.createObjectURL(new Blob(['\ufeff',content],{type:'text/csv;charset=utf-8'}))
  const a=document.createElement('a');a.href=url;a.download=name+'.csv';a.click()
  setTimeout(()=>URL.revokeObjectURL(url),1000)
 }
 return <Button onClick={download} disabled={!rows.length}>导出 CSV</Button>
}
function Metrics({items}){
 return <div className="ls-tiles">{items.map(([name,value,tip])=><div key={name}>
   <small>{name}</small><strong>{value}</strong>{tip&&<small>{tip}</small>}</div>)}</div>
}
function Chart({rows,metric,title,onPick,render,kind='trend'}){
 const [hover,setHover]=useState(null)
 const max=Math.max(1,...rows.map(r=>Math.abs(r[metric]??0)))
 const selected=rows[hover]||rows.at(-1)
 const label=r=>r.day?.slice(5)||r.label
 return <section className="ls-chart"><div className="between"><h3>{title}</h3>
  {selected&&kind==='trend'&&<small>{selected.day}　{render(selected[metric],selected)}</small>}</div>
  {!rows.length||!rows.some(r=>r[metric]!=null)?<p className="ls-empty">当前范围没有可计算的记录</p>:
   <div className={'ls-'+kind}>
   {rows.map((r,i)=>{
    const value=r[metric], caption=(r.day||r.label)+' · '+render(value,r)
    return <button key={i} type="button" title={caption} aria-label={caption} onMouseEnter={()=>setHover(i)}
     onFocus={()=>setHover(i)} disabled={!onPick} onClick={()=>onPick?.(r)}>
     <i className={value<0?'negative':''} style={{[kind==='trend'?'height':'width']:value==null?'0':(Math.abs(value)/max*100)+'%'}}/>
     <span>{label(r)}</span>
     {kind==='rank'&&<b>{render(value,r)}</b>}
    </button>
   })}
  </div>}
 </section>
}
function Dates({query,set,label="下单日期"}){
 return <DateRange label={label} start={query.from} end={query.to} onApply={(from,to)=>set({...query,from,to})}/>
}
function Loading({req}){
 return req.error?<p role="alert" className="ls-empty">{req.error} <Button onClick={req.retry}>重试</Button></p>:
  <p role="status" className="ls-empty">正在汇总系统快照…</p>
}
function CashSalesReference({session,go,coverage}){
 const req=useRead('/api/trade/orders?source=jackyun&view=evidence&group=status&scope=all',
  {validate:completedSales})
 const data=req.data, done=data?.completed
 const sameCoverage=coverage&&coverage.observed_at===data?.observed_at&&coverage.start===data?.start&&coverage.end===data?.end
 return <section className="ls-sale-reference" aria-label="吉客云分销销售参考">
  <div className="between"><h3>吉客云分销销售参考</h3>
   <Button kind="link" onClick={()=>go({page:'trade',view:'orders'})}>查看销售单</Button></div>
  <p className="ls-note">订单数据与财务单独立。以下是整份销售快照，不随上方收付款日期变化，不计入资金流入、应收或回款。</p>
  {!data?<Loading req={req}/>:!done?<p className="ls-empty">尚未取得吉客云销售订单快照。</p>:<>
   <Metrics items={[
    ['快照订单',number(data.summary.orders),'含未完成和已取消'],
    ['已完成订单',number(done.orders)],
    ['已完成商品销售额',done.unknown_sales?'缺金额，暂不合计':money(done.sale_cents),
    done.unknown_sales?'缺金额 '+number(done.unknown_sales)+' 行':null],
   ]}/>
   <p className="ls-note">{usesOrderCalendar(session)?'下单快照范围':'同步快照范围'}：{data.start.slice(0,10)} 至 {data.end.slice(0,10)} · 快照 {data.observed_at}
    {sameCoverage?' · 已采 '+number(coverage.days)+' / '+number(coverage.expected)+' 天'+(coverage.archive?'':'，归档覆盖待核'):' · 日覆盖未核实'}
    {data.state==='stale'&&' · 历史快照，待更新'}
    {data.excluded_orders>0&&' · 另有 '+number(data.excluded_orders)+' 单未纳入快照'}</p>
  </>}
 </section>
}
function Cash({feature,session,openFeature,go}){
 const [dates,set]=useState({}), [kind,choose]=useState('')
 const req=useRead('/api/local-stats?'+new URLSearchParams({view:'cash',...compact(dates)}))
 const [inspectSources,showSources]=useState(false)
 const canCollect=session.desk_access?.includes('/api/collection-desk')
 const balance=useRead(inspectSources&&canCollect?'/api/collection-desk?view=balances':'')
 const spend=req.data?.spend||[]
 const list=req.data?.rows||[], kinds=[...new Set(list.map(r=>r.label))]
 const rows=list.filter(r=>!kind||kind===r.label)
 const sum=k=>rows.reduce((x,r)=>x+r[k],0)
 const reported=spend.filter(r=>r.spend!=null), totalSpend=reported.reduce((sum,r)=>sum+r.spend,0)
 const cashUnverified=req.data?.ledger?(kind?'当前凭证类别无已登记流水':'当前期间无已登记流水'):'系统资金账本未连接'
 const groups=new Map()
 for(const r of rows){
  const k=r.day
  const t=groups.get(k)||{label:k,day:r.day,income:0,expense:0}
  t.income+=r.income;t.expense+=r.expense;t.total=t.income+t.expense
  groups.set(k,t)
 }
 const headers=['日期','凭证类别','笔数','流入（元）','流出（元）','净额（元）']
 const sources={sales:'销售财务单',payable:'应付单',settlement:'销售结算单',customer_balance:'客户余额',supplier_balance:'供应商余额'}
 return <section className="panel ls-root">
  <header className="between"><h2>{feature}</h2><div className="row">
    <Download name={feature} headers={headers} rows={rows.map(r=>[r.day,r.label,r.count,r.income/100,r.expense/100,(r.income-r.expense)/100])}/>
  </div></header>
  <div className="ls-bar"><Dates label="收付款 / 日报日期" query={dates} set={v=>{set(v);choose('')}}/>
   <label>凭证类别<select value={kind} onChange={e=>choose(e.target.value)}><option value="">全部类别</option>{kinds.map(k=><option key={k}>{k}</option>)}</select></label>
   <Button kind="link" onClick={()=>{choose('');set({})}}>重置</Button>
  </div>
  {!req.data?<><Loading req={req}/>
   {req.error&&session.desk_access?.includes('/api/sales-desk')&&
     <Button kind="link" onClick={()=>go({page:'trade',view:'orders'})}>单独查看吉客云销售单</Button>}</>:<>
   {!rows.length&&<div className="ls-cash-status">
    <div><strong>实际收付待核实</strong><p className="ls-note">{cashUnverified}。仅统计已登记收付凭证，进款草稿和吉客云订单金额不计入。{!req.data.ledger&&'请联系管理员检查当前账套连接。'}</p></div>
    {canCollect&&<div className="row">
      <Button kind="link" onClick={()=>openFeature('进款池')}>核对进款原单</Button>
      {req.data.ledger&&<Button kind="link" onClick={()=>openFeature('往来流水')}>查看回款凭证</Button>}
    </div>}
   </div>}
   <CashSalesReference {...{session,go}} coverage={req.data.order_coverage}/>
   <section className="ls-sale-reference ls-cash-ads" aria-label="千川全域消耗">
    <div className="between"><h3>千川全域消耗 · 资金参考</h3><Button kind="link" onClick={()=>go({page:'ads',view:'accounts'})}>查看账户日报</Button></div>
    {!spend.length?<p className="ls-note">{req.data.spend_state==='error'?'千川日报读取失败，未计为 0。':req.data.spend_state==='ready'?'所选日期没有千川日报。':'千川日报未导入。'}</p>:<>
     <Metrics items={[
      [reported.length===spend.length?'已报日期全域消耗合计':'已核实日期全域消耗小计',reported.length?money(totalSpend):'缺金额，暂不合计'],
      ['已报日期',number(spend.length)+' 天',spend[0].day+' 至 '+spend.at(-1).day],
      ...(reported.length<spend.length?[['缺金额日期',number(spend.length-reported.length)+' 天','不计入小计']]:[]),
     ]}/>
     <p className="ls-note">按日报日期筛选，只汇总实际有金额的日报，未采集日不记零。广告消耗不等于银行付款。</p>
     <Chart title="全域日耗趋势 · 点击柱形按日筛选" rows={spend} metric="spend" render={v=>v==null?amountStatus(null,'daily'):money(v)}
       onPick={r=>{choose('');set({from:r.day,to:r.day})}}/>
     <div className="between"><h3>全域消耗明细</h3>
       <Download name="千川全域日耗" headers={['日期','账户数','消耗（元）','缺金额账户','待核归属']} rows={spend.map(r=>[r.day,r.accounts,r.spend==null?'':r.spend/100,r.missing,r.review])}/></div>
       <Grid key={JSON.stringify(dates)} headers={['日期','账户数','全域消耗','缺金额账户','待核归属']} rows={[...spend].reverse()} values={r=>[r.day,r.accounts,r.spend,r.missing,r.review]} mapRow={r=>[r.day,r.accounts,r.spend==null?amountStatus(null,'daily'):money(r.spend),r.missing,r.review]}/>
    </>}
   </section>
   {rows.length>0&&<><h3>已登记收付流水</h3>
    <Metrics items={[['已登记流入',money(sum('income'))],['已登记流出',money(sum('expense'))],
     ['净流入',money(sum('income')-sum('expense'))],['凭证笔数',number(sum('count'))]]}/>
    <p className="ls-note">按系统已登记收付款日汇总，排除预收抵扣和分账依据。未接银行余额，销售额、开票额和草稿不计入现金。</p>
   <Chart title="每日收付规模 · 流入加流出" rows={[...groups.values()].reverse()} metric="total" render={money}
    onPick={r=>set({from:r.day,to:r.day})}/>
   <Grid key={JSON.stringify([dates,kind])} headers={headers} rows={rows} values={r=>[r.day,r.label,r.count,r.income,r.expense,r.income-r.expense]} mapRow={r=>[r.day,r.label,r.count,money(r.income),money(r.expense),money(r.income-r.expense)]}
   /></>}
   <details className="ls-cash-sources" onToggle={e=>showSources(e.currentTarget.open)}><summary>应收与财务来源</summary>
    {canCollect&&<> <div className="between"><h3>系统内应收池 · 不代表吉客云全量</h3><Button kind="link" onClick={()=>go({desk:'collection-desk',initial:'unpaid'})}>查看未回款</Button></div>
    {balance.data?<Grid headers={['来源','未结笔数','待核笔数','待收','逾期']} rows={(balance.data.groups||[])} values={g=>[g.origin,g.open,g.pending,g.balance,g.late_amount]} mapRow={g=>[g.origin,g.open,g.pending,money(g.balance),money(g.late_amount)]} empty="暂无已确认应收。"/>:<Loading req={balance}/>}</>}
    <div className="between"><h3>吉客云财务资料 · 原始范围</h3><Button kind="link" onClick={()=>openFeature('订单对账')}>订单对账</Button></div>
    <Grid headers={['类别','覆盖范围','记录数','来源状态']} rows={Object.entries(sources).map(([key,label])=>{
      const s=req.data.sources[key]||{}
      return [label,s.start?s.start.slice(0,10)+' 至 '+s.end.slice(0,10):'未提供',s.total??'未取得',
       s.origin==='observation'?'仅来源概况':s.state==='ready'?(s.total?'已读取':'当前财务单查询无记录'):s.state==='stale'?'上次快照':s.state==='error'?'待核对':'未导入']
    })}/>
   </details>
  </>}
 </section>
}

const share=v=>Number.isFinite(v)?(v*100).toLocaleString('zh-CN',{maximumFractionDigits:2})+'%':'待核'
const knownMoney=v=>Number.isSafeInteger(v)?money(v):'待核'
const attrHeaders=['层级','销售','品牌','可核完成销售金额（元）','可核公司销售金额占比','可核毛利（元）','公司毛利占比','有可核毛利行','毛利待核行','缺销售额行']
function attributionCSV(data){
 const out=[]
 const exported=(kind,who,brand,r)=>[kind,who,brand,r.sale_cents==null?'':r.sale_cents/100,
  Number.isFinite(r.sale_share)?share(r.sale_share):'',r.profit_cents==null?'':r.profit_cents/100,
  data.profit_share_scope==='company'&&Number.isFinite(r.profit_share)?share(r.profit_share):'',
  r.profit_lines,r.profit_missing,r.sale_missing]
 if(data.total)out.push(exported('公司口径','公司合计','',data.total))
 for(const r of data.rows||[]){
  out.push(exported('销售小计',r.owner,'',r))
  for(const b of r.brands||[])out.push(exported('品牌明细',r.owner,b.brand,b))
 }
 return out
}
function salesCoverage(data){
 const c=data.coverage_window
 if(!c)return null
 const range=c.source_start+' 至 '+c.source_end
 if(c.state==='outside')return {label:'超出当前快照范围',note:'系统订单快照范围为 '+range+'。所选日期尚无可核实数据，不是销售为零。',absent:true}
 if(c.state==='uncollected')return data.total?.lines?{label:'所选日期还未完成采集',note:'活跃订单源尚未采集，以下仅显示已取得的归档记录。'}:{label:'所选日期尚未采集',note:'已采 '+number(c.days)+' / '+number(c.expected)+' 天。历史补采前不能判断销售是否为零。',absent:true}
 if(c.state==='partial')return {label:'所选日期仅部分采集',note:'已采 '+number(c.days)+' / '+number(c.expected)+' 天。以下金额仅统计已取得的记录，未采日期不按零。'}
 if(c.state==='covered'&&!c.archive)return {label:'所选日期已采，历史归档待核',note:'已采 '+number(c.days)+' / '+number(c.expected)+' 天。归档未核实，无明细仍不能判为零。'}
 if(c.state==='covered')return {label:'所选日期已采并核对归档',note:'已采 '+number(c.days)+' / '+number(c.expected)+' 天。无符合筛选的已完成订单时才显示零。',complete:true}
 return {label:'当前快照没有完整的逐日采集记录',note:'有明细可显示金额，无明细不能确定是未采集还是无订单。'}
}

function Attribution({data,query,useRecent,go,onOwnerSaved,inspectStatuses}){
 const total=data.total, rows=data.rows||[]
 const [selected,select]=useState('')
 const fullProfit=data.profit_share_scope==='company'
 const range=salesCoverage(data)
 const blank=range?.absent||false
 const zero=range?.complete===true
 const aggregate=(value,lines)=>blank?'未采集':lines===0&&zero?money(0):knownMoney(value)
 const covered=data.coverage_window
 const recent=covered?.recent_from&&covered?.recent_to
 const coverageTip=Number.isSafeInteger(covered?.days)?' · 已采 '+number(covered.days)+' / '+number(covered.expected)+' 天':' · 采集覆盖未核'
 const fullSale=zero&&total.sale_missing===0&&!data.undated?.lines
 const pendingOwner=rows.find(r=>['未分配','销售待核','负责人待核'].includes(r.owner))
 const showProfit=total.profit_lines>0
 const picked=rows.find(r=>r.owner===selected)
 const brands=new Map()
 for(const r of rows)for(const b of r.brands||[]){
  if(!b.brand||b.brand==='品牌待核'||!Number.isSafeInteger(b.sale_cents))continue
  brands.set(b.brand,(brands.get(b.brand)||0)+b.sale_cents)
 }
 const top=[...brands].sort((a,b)=>b[1]-a[1])[0]
 const columns=['销售 / 品牌',fullSale?'已完成销售额':'已知完成销售额小计',fullSale?'公司销售占比':'已知公司销售占比',...(showProfit?['可核毛利','公司毛利占比','可核行 / 明细']:[])]
 const title=r=>r.profit_cents==null?'缺可比售价或成本；有售后等口径不可比的行不估利润':r.profit_missing?'仅有已核成本的可比明细小计，不代表全部毛利':'同口径售价减成本'
 const raw=r=>[r.owner||r.brand,r.sale_cents,r.sale_share,...(showProfit?[r.profit_cents,fullProfit?r.profit_share:null,r.profit_lines]:[])]
 const cells=r=>[r.owner||r.brand,<>{knownMoney(r.sale_cents)}{r.sale_missing>0&&<small>缺金额 {number(r.sale_missing)} 行</small>}</>,
  share(r.sale_share),...(showProfit?[<span title={title(r)}>{knownMoney(r.profit_cents)}</span>,fullProfit?share(r.profit_share):'待核',
   number(r.profit_lines)+' / '+number(r.lines)]:[])]
 const brandsText=r=>(r.brands||[]).slice(0,2).map(b=>b.brand).join('、')||'品牌待核'
 return <section className="ls-attribution" aria-label="销售贡献归因">
  <div className="ls-owner-intro">
   <div><h3>经营摘要</h3><p>看规模、品牌贡献和利润数据缺口；个人归因只在明细里展开。</p></div>
   <small>下单日 {query.from||data.first||'未确认'} 至 {query.to||data.last||'未确认'} · 吉客云快照 {data.source?.slice(0,16)||'时间未提供'}</small>
  </div>
  {!rows.length&&!blank&&<div className="ls-cash-status">
    <p className="ls-note">销售归因仅统计已完成订单。本次没有可归因的明细，可按订单状态查看在途和待审订单。</p>
    <Button kind="link" onClick={inspectStatuses}>按状态查销售单</Button>
  </div>}
  {range&&<div className="ls-warn" role="status"><strong>{range.label}</strong> · {range.note}{(range.absent||data.coverage_window.state==='partial')&&recent&&
   <Button kind="link" onClick={()=>useRecent(covered.recent_from,covered.recent_to)}>查看最近连续已采日期</Button>}</div>}
  {data.undated?.lines>0&&<div className="ls-warn" role="status">缺下单日 {number(data.undated.lines)} 行（{number(data.undated.orders)} 单），已知金额 {knownMoney(data.undated.sale_cents)}{data.undated.sale_missing>0?'，另有 '+number(data.undated.sale_missing)+' 行缺金额':''}；{data.whole_export?'已计入快照合计，不计入走势图。':'未计入按日期统计。'}</div>}
  {total.sale_missing>0&&<p className="ls-note">缺金额 {number(total.sale_missing)} 行。已知小计不代表完整销售额。</p>}
  <Metrics items={[
   [fullSale?'公司已完成销售额':'公司已知销售额',aggregate(total.sale_cents,total.lines),(blank?'未取得订单快照':total.orders||zero?number(total.orders)+' 单已完成':'无可核已完成订单')+coverageTip],
   [query.owner?'所选销售贡献':'主要品牌',query.owner?aggregate(rows[0]?.sale_cents,rows[0]?.lines||0):top?.[0]||(blank?'未采集':'待核'),query.owner?(fullSale?'占公司 ':'占已知公司金额 ')+share(rows[0]?.sale_share):top?money(top[1])+(fullSale?' · 已完成销售':' · 已知销售小计'):null],
   ...(!query.owner?[['销售归属待补',!Number.isSafeInteger(total.sale_cents)?'待核':pendingOwner?share(pendingOwner.sale_share):fullSale?'无待补':'可核行中无待补',pendingOwner?knownMoney(pendingOwner.sale_cents)+' 未分配':'以当前可核口径为准']]:[]),
   ['公司可核毛利',knownMoney(total.profit_cents),number(total.profit_lines)+' / '+number(total.lines)+' 行可核'],
  ]}/>
  <div className="ls-owner-note">
   {pendingOwner&&Number.isFinite(pendingOwner.sale_share)&&pendingOwner.sale_share>=.1?'优先补负责人归属；未分配金额不计入个人。':''}
   {!fullProfit?' 毛利占比待核，缺成本不按零。':''}
  </div>
  <SalesOwnerReview review={data.owner_review} {...{go}} onSaved={onOwnerSaved}/>
  {!blank&&<SalesAttributionCharts data={data} from={query.from} to={query.to} owner={query.owner}/>}
  <details className="ls-owner-drill">
   <summary><span><b>销售与品牌明细</b><small>按需查看个人和品牌贡献</small></span><span className="ls-expand-icon" aria-hidden="true"/></summary>
   <div className="ls-owner-drill-content">
    {!rows.length?<p className="ls-empty">{blank?'所选日期无已采订单数据。':zero?'已采范围内没有符合筛选的已完成订单。':'当前快照没有可归因的已完成记录。'}</p>:<>
     <Grid label="销售贡献明细" key={JSON.stringify(query)} headers={[...columns,'主要品牌','操作']} rows={rows}
      values={r=>[...raw(r),brandsText(r)]} mapRow={r=>[...cells(r),brandsText(r)+(r.brands?.length>2?' 等 '+number(r.brands.length)+' 个':''),
       <Button kind="link" aria-expanded={picked===r} onClick={()=>select(picked===r?'':r.owner)}>{picked===r?'收起':'查看品牌'}</Button>]}/>
     {picked&&<section className="ls-owner-picked" aria-label={picked.owner+' · 品牌展开'}><h4>{picked.owner} · 品牌贡献</h4>
      <Grid label={picked.owner+'的品牌贡献'} key={picked.owner} headers={columns} rows={picked.brands||[]} values={raw} mapRow={cells}/></section>}
    </>}
    <p className="ls-note">公司分母同日期、客户、品牌、平台和商品筛选，含未分配；按销售筛选不改变分母。毛利＝售价减同单行成本，不扣其他费用。订单金额不是回款。</p>
   </div>
  </details>
 </section>
}

function Sales({feature,go,session}){
 const [historic,archive]=useState(false)
 const [ownerReceipt,setOwnerReceipt]=useState('')
 const [settings,setSettings]=useState('')
 const [view,setView]=useState('attribution')
 const templates=settings==='templates', custom=settings==='metrics'
 const [screen,expand]=useState(false)
 const attributing=view==='attribution'&&!screen
 const holiday=screen
 const book=useLocalBook(custom?'metrics':templates?'templates':'')
 const saved=book.rows
 const pending=!!(book.loading||book.error||book.saving)
 const [form,set]=useState({}),[query,apply]=useState({}),[by,group]=useState('client'),[metric,select]=useState('sale')
 const [name,rename]=useState(''),[note,tell]=useState(''),[target,goal]=useState('')
 const [formula,define]=useState({a:'sale',b:'orders',percent:false})
 const req=useRead('/api/local-stats?'+new URLSearchParams({...(historic?{history:1}:{}),...(attributing?{view:'attribution'}:{by}),...compact(query)}))
 const expected=req.data&&attributing===Object.hasOwn(req.data.total||{},'sale_cents')
 const data=expected?req.data:null,total=data?.total||{}
 const periodCoverage=data?salesCoverage(data):null
 function reset(){set({});apply({});tell('')}
 function changeView(value){
  setView(value)
  const preset={overview:['client','sale'],volume:['day','qty'],product:['sku','qty']}
  if(preset[value]){group(preset[value][0]);select(preset[value][1]);goal('')}
 }
 async function commit(items){
  try{await book.save(items);tell('已保存至当前账套');return true}
  catch(error){tell(error.message||'保存失败，请刷新后重试。');return false}
 }
 async function store(){
  const title=name.trim()
  if(!title)return tell('请填写名称')
  if(saved.some(t=>t.name===title))return tell('名称已存在，请改名或先移除旧版。')
  if(saved.length>=30)return tell('最多保存 30 项，请先移除不再使用的记录。')
  if(form.from&&form.to&&form.from>form.to)return tell('请检查日期范围。')
  apply(form)
  if(await commit([{name:title,by,metric,query:form,formula},...saved]))rename('')
 }
 function pick(t){setView('overview');group(t.by);select(t.metric);set(t.query);apply(t.query);define(t.formula);tell('已套用「'+t.name+'」')}
 function drill(r){
  if(by==='sku')return go({page:'trade',view:'orders',q:r.sku||r.label})
  if(by==='day')return r.label==='日期未提供'?undefined:oneDay({day:r.label})
  if(!Object.hasOwn(data.options,by))return go({page:'trade',view:'orders'})
  const next={...query,[by]:r.label};set(next);apply(next);group('sku')
 }
 function oneDay(r){const next={...query,from:r.day,to:r.day};set(next);apply(next)}
 const rows=useMemo(()=>attributing?[]:[...(data?.rows||[])].sort((a,b)=>by==='day'?b.label.localeCompare(a.label):(b[metric]??-Infinity)-(a[metric]??-Infinity)),[attributing,data,by,metric])
 const top=useMemo(()=>{
  const known=rows.filter(x=>x[metric]!=null)
  return (by==='day'?known.sort((a,b)=>b[metric]-a[metric]):known).slice(0,5)
 },[rows,by,metric])
 const unit=types[metric]?'元':metric==='orders'?'单':metric==='qty'||metric==='gift'?'件':'行'
 const calcName=fields[formula.a]+' ÷ '+fields[formula.b]+(formula.percent?'（%）':'')
 const keys=metric==='qty'?['qty','gift','orders','sale','missing']:['orders','qty','sale','missing','priced','net']
 const headers=[dims[by],...(by==='sku'?['SKU','规格']:[]),...keys.map(k=>k==='missing'?'缺金额行':fields[k]+(types[k]?'（元）':'')),...(custom?[calcName]:[])]
 const goalIssue=activityGoalIssue(data,metric,periodCoverage?.complete===true)
 const hasGoal=Number.isFinite(Number(target))&&Number(target)>0
 const pct=hasGoal&&!goalIssue?total[metric]/(types[metric]?100:1)/Number(target)*100:null
 const chartValue=(value,row)=>{
  const partial=metric==='sale'&&row.missing>0?'缺金额 '+number(row.missing)+' 行':metric==='net'&&row.priced<row.lines?'待核价 '+number(row.lines-row.priced)+' 行':!periodCoverage?.complete?'日期覆盖未全':''
  return fmt(value,metric,row)+(partial?' · '+(value==null?'':'已知小计，')+partial:'')
 }
 const filters=useMemo(()=>Object.fromEntries(['client','brand','owner','platform'].map(k=>[k,[
  {value:'',label:'全部'+dims[k]},...[...new Set([...(data?.options?.[k]||[]),form[k]].filter(Boolean))].map(value=>({value,label:value}))
 ]])),[data?.options,form.client,form.brand,form.owner,form.platform])
 return <section className={'panel ls-root'+(holiday?' ls-event':'')+(screen?' ls-screen':'')}>
  <header className="between"><h2>{feature}</h2><div className="row">
   {session?.historyAccess&&<Button kind="soft" onClick={()=>{archive(!historic);set({});apply({});setOwnerReceipt('')}}>{historic?'返回近期统计':'查历史统计'}</Button>}
   <Button onClick={()=>expand(!screen)}>{screen?'退出大屏':'活动大屏'}</Button>
   <Button aria-expanded={!!settings} onClick={()=>{setSettings(settings?'':'templates');rename('');tell('')}}>报表设置</Button>
   {attributing?<Download name={feature+'-销售与品牌'} headers={attrHeaders} rows={data?.total?attributionCSV(data):[]}/>:<Download name={feature+'-'+dims[by].replace(' / ','-')} headers={headers} rows={rows} mapRow={r=>[r.label,...(by==='sku'?[r.sku,r.spec]:[]),
     ...keys.map(k=>types[k]&&r[k]!=null?r[k]/100:r[k]),...(custom?[calculate(r,formula)]:[])]}/>}
  </div></header>
  <form className="ls-bar ls-filter-panel" aria-label="销售仪盘表筛选" onSubmit={e=>{e.preventDefault();apply(form);tell('')}}>
   <Dates query={form} set={next=>{set(next);apply(next);tell('')}}/>
   {['client','brand','owner','platform'].map(k=><label key={k}>{dims[k]}<SmartSelect label={dims[k]} value={form[k]||''} onChange={v=>set({...form,[k]:v})}
    options={filters[k]}/></label>)}
   <label>商品<input type="search" maxLength={120} placeholder="品名、规格、SKU" value={form.q||''} onChange={e=>set({...form,q:e.target.value})}/></label>
   <label>查看方式<select value={screen&&view==='attribution'?'overview':view} aria-label="查看方式" onChange={e=>changeView(e.target.value)}>
    <option value="attribution" disabled={screen}>销售归因</option><option value="overview">销售总览</option><option value="volume">销量趋势</option><option value="product">商品排行</option>
   </select></label>
   {!attributing&&<><label>分组<select value={by} onChange={e=>group(e.target.value)}>{Object.entries(dims).map(([k,v])=><option key={k} value={k}>{v}</option>)}</select></label>
   <label>图表指标<select value={metric} onChange={e=>{select(e.target.value);goal('')}}>{Object.entries(fields).map(([k,v])=><option key={k} value={k}>{v}</option>)}</select></label></>}
   {holiday&&<label>活动目标（{unit}）<input type="number" min="0" placeholder="输入目标" value={target} onChange={e=>goal(e.target.value)}/></label>}
   <div className="ls-filter-actions"><Button kind="primary" type="submit">查询</Button><Button kind="link" onClick={reset}>重置</Button></div>
  </form>
  {settings&&<section className="ls-settings" aria-label="报表设置">
   <div className="row">
    {[['templates','报表模板'],['metrics','自定义指标']].map(([id,label])=><Button key={id} kind={settings===id?'primary':'soft'}
     aria-pressed={settings===id} onClick={()=>{setSettings(id);rename('');tell('')}}>{label}</Button>)}
   </div>
   <div className="ls-bar ls-subbar">
   {custom&&<>{['a','b'].map((k,i)=><label key={k}>{i?'除以':'分子'}<select value={formula[k]} onChange={e=>define({...formula,[k]:e.target.value})}>
     {Object.entries(fields).map(([k,v])=><option key={k} value={k}>{v}</option>)}</select></label>)}
    <label><span><input type="checkbox" checked={formula.percent} onChange={e=>define({...formula,percent:e.target.checked})}/> 百分比</span></label></>}
   {(templates||custom)&&<><label>{custom?'指标':'模板'}名称<input maxLength={32} value={name} placeholder={custom?'如 客单价':'如 品牌月报'} onChange={e=>rename(e.target.value)}/></label>
    <Button kind="soft" disabled={pending} onClick={store}>保存{custom?'指标':'模板'}</Button></>}
  </div>
   <div className="ls-saved">
   {saved.map(t=><span key={t.name}><Button kind="link" onClick={()=>pick(t)}>{t.name}</Button>
    <button type="button" disabled={pending} aria-label={'删除 '+t.name} onClick={()=>commit(saved.filter(x=>x!==t))}>×</button></span>)}
   <small role="status">{book.error?'系统模板读取失败，请刷新后重试。':book.loading?'正在读取…':note||'筛选条件和显示设置保存在当前账套。'}</small></div>
  </section>}
  {attributing&&ownerReceipt&&<p role="status">{ownerReceipt}</p>}
  {!data?<Loading req={req}/>:attributing?<Attribution data={data} query={query} {...{go}}
   inspectStatuses={()=>{set(query);changeView('overview');group('status');select('orders')}} onOwnerSaved={message=>{setOwnerReceipt(message);req.retry()}} useRecent={(from,to)=>{const next={...query,from,to};set(next);apply(next)}}/>:<>
   <p className="ls-note">下单日 {query.from||data.first||'未确认'} 至 {query.to||data.last||'未确认'} · 快照 {data.source} · 全表已排除取消及取消中 {number(data.cancelled)} 单
    {data.excluded>0&&' · 另有 '+data.excluded+' 单未纳入快照'}
    {JSON.stringify(compact(query))!==JSON.stringify(compact(form))&&' · 筛选已修改，请点击查询'}</p>
   {periodCoverage&&<div className="ls-warn" role="status"><strong>{periodCoverage.label}</strong> · {periodCoverage.note}</div>}
   {!rows.length&&<div className="ls-cash-status">
     <p className="ls-note">{periodCoverage?.absent?'当前日期未覆盖，请检查采集窗口。':Object.keys(compact(query)).length?'当前筛选没有有效销售单。':'当前快照未查到有效销售单，请核对原单状态及采集时间。'}</p>
     {Object.keys(compact(query)).length?<Button kind="link" onClick={reset}>清除查询条件</Button>:
       <Button kind="link" onClick={()=>go({page:'trade',view:'orders'})}>核对吉客云销售单</Button>}
   </div>}
   {data.undated.lines>0&&<div className="ls-warn">缺下单日 {number(data.undated.lines)} 行，已知金额 {money(data.undated.sale)}{data.whole_export?'，已计入快照合计，不计入按日趋势。':'，未计入指定日期统计。'}</div>}
   <Metrics items={[[total.missing?'已知商品金额':'商品销售金额',periodCoverage?.absent?'未采集':fmt(total.sale,'sale',total),total.missing?'缺金额 '+total.missing+' 行':null],
    ['有效订单',periodCoverage?.absent?'未采集':number(total.orders),'按吉客云订单编号去重'],['下单件数',periodCoverage?.absent?'未采集':number(total.qty),'含赠品 '+number(total.gift)+' 件'],
    custom?[calcName,calculate(total,formula),'未计算时显示具体原因']:holiday?['目标达成',pct==null?(hasGoal?'暂不计算':'未设目标'):pct.toFixed(1)+'%',hasGoal&&goalIssue?goalIssue:fields[metric]]:
     ['已核价净额',fmt(total.net,'net',total),number(total.priced)+' 行已核 · '+number(total.lines-total.priced)+' 行待核']]}/>
   {holiday&&pct!=null&&<progress max="100" value={Math.max(0,Math.min(100,pct))} aria-label="活动目标进度"/>}
   {rows.length>0&&<><div className="ls-graphs">
    <Chart title={fields[metric]+' · 下单日'} metric={metric} rows={data.days} render={chartValue} onPick={oneDay}/>
    <Chart title={dims[by]+' · 前五'} metric={metric} kind="rank" rows={top} render={chartValue} onPick={drill}/>
   </div>
   <div className="between"><h3>{dims[by]}明细 · {number(rows.length)} 组</h3>
    <small>销售金额按原单统计，核价净额已扣确认退款。不同分组的订单数可能重叠。</small></div>
   <Grid key={JSON.stringify([query,by,metric,custom,formula])} headers={headers} rows={rows}
    values={r=>[r.label,...(by==='sku'?[r.sku,r.spec]:[]),...keys.map(k=>r[k]),...(custom?[ratioStatus(r,formula)?undefined:r[formula.a]/r[formula.b]]:[])]} mapRow={r=>[
    <Button kind="link" onClick={()=>drill(r)}>{r.label}</Button>,...(by==='sku'?[r.sku||'未提供',r.spec||'未提供']:[]),
    ...keys.map(k=>k==='net'&&r.net!=null&&r.priced<r.lines?fmt(r.net,k,r)+' · 小计（'+number(r.priced)+'/'+number(r.lines)+' 行）':fmt(r[k],k,r)),...(custom?[calculate(r,formula)]:[])]}/>
   </>}
  </>}
 </section>
}
export default function LocalStats({feature,openFeature,go,data}){
 const session=data?.session
 if(session?.role!=='admin'||session.ai_reader||session.ad_scoped||session.modules!=null||
    (!session.full_suite&&session.localContext!=='acceptance'))return <p role="alert">仅限有统计权限的工作台管理员查看。</p>
 const Component=feature==='资金报表'?Cash:Sales
 return <Component key={session.username+':'+feature} feature={feature} openFeature={openFeature} go={go} session={data.session}/>
}
