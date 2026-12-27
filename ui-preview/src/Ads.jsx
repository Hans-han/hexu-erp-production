import React,{useEffect,useState} from 'react'
import {IconArrowLeft,IconSearch,IconChevronRight,IconChevronDown,IconInfoCircle,IconCalculator} from '@tabler/icons-react'
import {Tabs,Tag,DayPick,Button,money,shortDate} from './ui.jsx'
import {clients,FIRST_DAY,LAST_DAY,shift,spend} from './model.js'
import {idsOf,cost,growth,period,dates,mtd,accountList} from './reporting.js'
import {Trend,clientRoute,Change,ClientName} from './Overview.jsx'
import {Rebate} from './Rebate.jsx'
import {adDirectory,directoryPrioritySpend} from './adDirectory.js'
import {adCapture,companyAccounts,ownedSpend,ownershipPending,pendingAccounts} from './liveModel.js'
import {fixedCompany} from './liveReporting.js'
import {monthlyCSV,downloadCSV,directorySpend,percent} from './adMonitorRows.js'
import {useRead} from './liveApi.js'
import {accountRunway,clientRunway,comparisonWindow,completeSum,formatDays,monitorIndex,spendDifference} from './adRunway.js'
import {prioritizeDirectory} from './adPriority.js'
import AdPriorityButton from './AdPriorityButton.jsx'
import AdBoard from './AdBoard.jsx'
import {StandaloneMaterials} from './AdMaterials.jsx'
import {beijingToday} from './brandWeeks.js'
import LocalBrandSpend from './LocalBrandSpend.jsx'
import {balanceDirectoryStatus} from './adDirectoryBalance.js'
import './ads.css'

// Keep the directory and its tabs mounted in one module. Brand data is still fetched
// only when the user chooses it; switching is not another lazy loading waterfall.
export function AdReports(props){
 const {session,route,go,openDesk,day,localReport}=props
 if(!localReport||route.client)return <Ads {...props}/>
 const today=session.today||beijingToday()
 const options=[['clients','客户清单'],['accounts','投放账户'],['brands','品牌日耗']]
 if(props.localMaterials)options.push(['materials','素材明细'])
 const selected=options.some(([view])=>route.view===view)?route.view:'clients'
 return <div className="stack">
  <div className="between">
   <Tabs label="客户与广告视图" options={options} value={selected}
     onChange={view=>{if(view!==selected)go({page:'ads',view})}}/>
   {session.desk_access?.includes('/api/ad-monitor')&&<div className="row">
     <Button kind="soft" onClick={()=>openDesk('ad-monitor',{reportKind:'day',through:day})}>日报</Button>
     <Button kind="soft" onClick={()=>openDesk('ad-monitor',{reportKind:'week_current'})}>本周周报</Button>
     <Button kind="soft" onClick={()=>openDesk('ad-monitor')}>今日余额预警</Button>
   </div>}
  </div>
  {selected==='materials'?<StandaloneMaterials key={route.metric||'first'} initialMetric={route.metric==='quality'?'quality':'first'} day={today} today={today} dedicated/>:
   selected==='brands'?<><div className="page-heading"><h1>客户与广告</h1></div><LocalBrandSpend/></>:<Ads {...props} directoryTabsInHeader/>}
 </div>
}

const views=[['daily','日耗明细'],['rebate','返点试算'],['month','月度核对']]
const displayDay=d=>shortDate(d)+' · '+['周日','周一','周二','周三','周四','周五','周六'][new Date(d+'T00:00Z').getUTCDay()]
const valueLabel=r=>r.missing?'未取得':r.policyPending?'待核规则':money(r.bonus)

function Difference({amount,base}){
 const delta=spendDifference(amount,base)
 return <span className="ax-change"><span className={delta>0?'rise':delta<0?'fall':''}>{delta>0?'+':''}{money(delta)}</span>
   <Change value={growth(amount,base)}/></span>
}

function Runway({value,group}){
 if(!value)return <>—</>
 const {low,pending,days,incomplete,alert,status}=value
 const attention=pending>0||incomplete
 return <div className="ax-runway">
   {days!=null&&<span>{group?(attention?'已知最短 ':'最短 '):''}{formatDays(days)}</span>}
   {group?<>{low>0&&<Tag tone="red">{low} 户不足 2 天</Tag>}
    {attention?<Tag tone="amber">{pending?pending+' 户待核':'日报不全'}</Tag>:
      low===0&&<Tag tone="green">{days==null?'近七日无消耗':'余额充足'}</Tag>}</>:
    <Tag tone={alert===true?'red':alert===false?'green':'amber'}>{alert===true?'不足 2 天':status}</Tag>}
 </div>
}

function AdDirectory({monitor,canCompare,today,day,setDay,go,route,directory,update,adPriority,setAdPriority,directoryTabsInHeader,localEvidence}){
 const {q,open,activeOnly,customer=''}=directory, accounts=route.view==='accounts'
 const windowDays=comparisonWindow(day,today)
 const {observation,end,previous,current}=windowDays
 const watch=Boolean(monitor&&today&&observation)
 const result=useRead(watch?'/api/ad-monitor?'+new URLSearchParams({kind:'monitor',day:observation}):'',{auto:true})
 const balances=watch&&!result.stale?monitorIndex(result.data,windowDays):null
 const source=customer?clients.filter(c=>c.id===customer):clients
 const matches=adDirectory(day,q,activeOnly,source,balances,day===today)
 const pending=customer?[]:pendingAccounts(day).filter(a=>(!activeOnly||a.cost>0)&&
   (a.name+' '+a.id).toLowerCase().includes(q.trim().toLowerCase()))
 const filtered=!!(customer||q.trim()||activeOnly)
 const reportScope=list=>({scopeIds:list.map(a=>a.id),scopeOwners:list.map(a=>[a.id,a.client.id]),
   companyId:customer,client:source.length===1&&customer?source[0].name:''})
 const scope=filtered?{...reportScope(matches.rows),scopeLabel:[customer&&source[0]?.name,q.trim(),activeOnly?'仅有消耗':''].filter(Boolean).join(' · ')}:{}
 useEffect(()=>{
  if(!watch)return
  const refresh=()=>result.retry()
  window.addEventListener('hexu:ad-balance',refresh)
  return ()=>window.removeEventListener('hexu:ad-balance',refresh)
 },[watch,result.retry])
 const recent=dates(end,7)
 const currentLabel=(current?'昨日全域消耗':'所选日全域消耗')+' '+shortDate(end)
 const previousLabel=(current?'前天消耗':'前日消耗')+' '+shortDate(previous)
 const snapshots=new Map()
 function snapshot(a,client){
  const key=client.id+'|'+a.id
  if(!snapshots.has(key)){
   const daily=recent.map(date=>spend(a.id,date))
   snapshots.set(key,{daily,runway:balances&&accountRunway(balances.get(a.id),a,client.id,daily)})
  }
  return snapshots.get(key)
 }
 const {rows,companies}=watch&&adPriority?prioritizeDirectory(matches,a=>{
  const {daily,runway}=snapshot(a,a.client)
  // The priority button labels the last completed date, even when viewing today.
  return {spend:directoryPrioritySpend(a,a.client.id,daily[6],balances),balance:runway?.balance}
 }):matches
 function numbers(c,group,stats,account=null){
  const ids=group===c.accounts?idsOf(c):group?.map(a=>a.id)
  const daily=account?snapshot(account,c).daily:recent.map(date=>cost(ids,date))
  const amount=daily[6],base=daily[5],total=completeSum(daily)
  const promo=watch&&directorySpend(account?[account]:group,balances,c.id,day===end?amount:stats.today,day===today,id=>spend(id,day))
  const cash=v=>v==null?'待核':money(v)
  const runway=!balances?null:account?snapshot(account,c).runway:
    clientRunway(group.map(a=>snapshot(a,c).runway),total!=null&&stats.today!=null)
  return <>
   {day!==end&&<td className="num" data-label="当日全域消耗">{money(stats.today)}</td>}
   <td className="num" data-label={currentLabel}><b>{money(amount)}</b>
   </td>
   {watch&&[['total','推广消耗'],['grant','赠款消耗'],['paid','非赠款消耗']].map(([k,label])=>
     <td className="num ax-split" key={k} data-label={label}>{k==='total'&&<b>合计 {cash(promo?.amount)}</b>}<span>标准 {cash(promo?.standard[k])}</span>
       <small>全域 {cash(promo?.full[k])}</small></td>)}
   {watch&&<td className="num ax-split" data-label="素材占比"><span>首发 {cash(promo?.first)} · {percent(promo?.firstBps)||'—'}</span>
     <small>优质 {cash(promo?.quality)} · {percent(promo?.qualityBps)||'—'}</small></td>}
   <td className="num" data-label={previousLabel}>{money(base)}</td>
   <td className="num" data-label="消耗差额 / 环比"><Difference amount={amount} base={base}/></td>
   <td className="num" data-label="近 7 日日均">{money(total==null?null:Math.round(total/7))}</td>
   {watch&&<><td className="num" data-label={account?'单户余额':'单户余额合计'}>{money(runway?.balance)}</td>
    <td className="num" data-label="可用天数 / 预警"><Runway value={runway} group={!account}/></td></>}
   <td className="num" data-label="本月累计">{stats.month==null&&dates(day,+day.slice(-2)).some(d=>
     account?ownershipPending(d,c.id,account.id):group===c.accounts?ownershipPending(d,c.id):group.some(a=>ownershipPending(d,c.id,a.id)))
     ?<Tag tone="amber">归属待核</Tag>:money(stats.month)}</td>
  </>
 }
 const filterKey=`${day}|${customer}|${q}|${activeOnly?1:0}`
 const [closed,setClosed]=useState({key:'',ids:[]})
 const closedIds=closed.key===filterKey?closed.ids:[]
 const hasPartial=!accounts&&companies.some(c=>c.matches.length<c.accounts.length)
 const pageSize=30, pageCount=Math.ceil(rows.length/pageSize)
 const {accountPage}=directory
 const pageKey=filterKey+'|'+Boolean(adPriority)
 const page=Math.min(accountPage?.key===pageKey?accountPage.index:0,Math.max(0,pageCount-1))
 const start=page*pageSize
 const changePage=index=>update({accountPage:{key:pageKey,index}})

 function detail(c,view,id=''){go({...clientRoute(c,view,id),origin:accounts?'accounts':'clients',scroll:window.scrollY})}
 function clientActions(c){return <div className="action-pair"><Button kind="link" onClick={()=>detail(c,'daily','')}>客户日耗</Button><Button kind="link" onClick={()=>detail(c,'rebate','')}>客户返点</Button></div>}
 function accountActions(c,id){return <div className="action-pair"><Button kind="link" onClick={()=>detail(c,'daily',id)}>查日耗</Button><Button kind="link" onClick={()=>detail(c,'rebate',id)}>试算返点</Button></div>}

 function toggleClient(id,partial,expanded){
  if(partial){
   setClosed({key:filterKey,ids:expanded?[...closedIds,id]:closedIds.filter(x=>x!==id)})
  }else{
   update({open:expanded?open.filter(x=>x!==id):[...open,id]})
  }
 }

 function lowDot(items,client){
  if(!watch||!balances)return null
  const {low}=balanceDirectoryStatus(items.map(a=>snapshot(a,client).runway))
  if(!low)return null
  const label=observation+' · '+low+' 个已核账户余额不足 2 天'
  return <span className="ax-balance-dot" role="img" aria-label={label} title={label}/>
 }

 function accountRow(a,sub=false){
  const v=spend(a.id,day)
  return <tr className={sub?'ads-sub':''} key={a.id}>
   <td><button className="account-link" onClick={()=>detail(a.client,'daily',a.id)}>{a.name}<small>{a.id}</small></button>
    {!sub&&<small className="ax-client-balance">{a.client.name}{lowDot([a],a.client)}</small>}</td>
   {numbers(a.client,null,{today:v,month:mtd([a.id],day)},a)}
   <td className="num">{accountActions(a.client,a.id)}</td></tr>
 }

 function clientRow(c){
  const total=c.accounts.length, matchedCount=c.matches.length, partial=matchedCount<total
  const expanded=partial?!closedIds.includes(c.id):open.includes(c.id)
  return <React.Fragment key={c.id}>
   <tr><td><div className="row"><button className="ax-expand" aria-label={(expanded?'收起':'展开')+c.name+'账户'} aria-expanded={expanded} onClick={()=>toggleClient(c.id,partial,expanded)}>{expanded?<IconChevronDown size={15}/>:<IconChevronRight size={15}/>}</button>
    <ClientName client={c} onClick={()=>detail(c,'daily','')}/>{lowDot(c.matches,c)}</div>
    <small className="ax-count">{partial?`匹配 ${matchedCount} / ${total} 户`:`${total} 户`}</small></td>
   {numbers(c,c.accounts,c.full)}
   <td className="num">{clientActions(c)}</td></tr>
   {expanded&&partial&&matchedCount>1&&<tr className="ads-sub">
     <td>筛选账户小计<small>{matchedCount} 户</small></td>
     {numbers(c,c.matches,c.matched)}<td/></tr>}
   {expanded&&c.matches.map(a=>accountRow(a,true))}</React.Fragment>
 }

 function selectMatch(e){
  if(e.key!=='Enter'||e.nativeEvent.isComposing||!q.trim())return
  if(!accounts&&companies.length===1&&companies[0].name.toLowerCase().replace(/\s/g,'').includes(q.toLowerCase().replace(/\s/g,''))){
   detail(companies[0],'daily')
  }else if(rows.length===1)detail(rows[0].client,'daily',rows[0].id)
 }
 function clear(){
  update({q:'',customer:'',open:[],activeOnly:false})
  setClosed({key:'',ids:[]})
 }

 const lowRows=balances?rows.filter(a=>snapshot(a,a.client).runway?.alert===true):[]
 const balanceStatus=balanceDirectoryStatus(balances?rows.map(a=>snapshot(a,a.client).runway):null)
 return <div className="stack ad-root">
  <div className="page-heading"><h1>客户与广告</h1><div className="row">
    {watch&&filtered&&<Button kind="soft" onClick={()=>monitor(scope)}>查看当前筛选的监控</Button>}
    <DayPick day={day} setDay={setDay}/></div></div>
  <section className="panel">
   <div className="panel-head ax-filter">
   <select value={customer} aria-label="筛选广告客户" onChange={e=>update({customer:e.target.value})}>
    <option value="">全部客户</option>
    {customer&&!source.length&&<option value={customer}>该客户当日无记录</option>}
    {clients.map(c=><option key={c.id} value={c.id}>{c.name}</option>)}
   </select>
   <label className="ax-query"><IconSearch size={17}/><input type="search" placeholder="客户、投放名称或账户 ID" aria-label="筛选客户与账户" value={q} onChange={e=>update({q:e.target.value})} onKeyDown={selectMatch}/></label>
   <label className="ax-active"><input type="checkbox" checked={activeOnly} onChange={e=>update({activeOnly:e.target.checked})}/>仅看当日有消耗</label>
   <span className="ax-meta">{filtered?'匹配 ':''}{companies.length} 家客户 · {rows.length} 个账户</span>
   {(filtered||q)&&<Button kind="link" onClick={clear}>查看全部 {accountList.length} 户</Button>}
   {watch&&<small className="ax-balance-summary" role="status">{result.loading?'正在核对单户余额…':balanceStatus.text}</small>}
   {lowRows.length>0&&<Button className="ax-low-link" kind="link" onClick={()=>monitor({...reportScope(lowRows),scopeLabel:'预警账户',status:'low'})}>查看预警账户</Button>}</div>
   {pending.length>0&&<details className="ax-scope">
    <summary>归属待核 · {pending.length} 户 · 全域消耗 {money(completeSum(pending.map(a=>a.cost)))}</summary>
    <p>以下原始金额保留在全域总额中，暂不计入客户、环比和返点。</p>
    {pending.map(a=><p key={a.id}>{a.name} · {a.id}　{money(a.cost)}</p>)}
   </details>}
   {rows.length>0&&<AdBoard {...{rows,companies,canCompare,day,setDay,watch,balances,accounts,directory,update}}
     isToday={day===today} localEvidence={localEvidence} onAccount={a=>detail(a.client,'daily',a.id)}/>}
  </section>
  <section className="panel">
   <div className="between ab-list-head">
    {!directoryTabsInHeader&&<Tabs options={[['clients','客户清单'],['accounts','投放账户']]} value={accounts?'accounts':'clients'} onChange={view=>go({page:'ads',view})}/>}
    {watch&&<AdPriorityButton active={adPriority} onChange={setAdPriority} date={end}/>}
   </div>
   {hasPartial&&<div className="ax-scope"><IconInfoCircle size={15}/><span>看板和排行仅统计匹配账户。下表客户合计包含全部账户，展开后查看匹配明细。</span></div>}
   <details className="ab-rules"><summary>统计口径与余额预警规则</summary><div className="ax-period">
    <span>全域消耗差额 = {end} − {previous}。全域近 7 日日均按 {windowDays.start} 至 {end} 计算，缺报不补零。</span>
    {watch&&<span>{observation} {current?'单户余额':'历史单户余额'} · 低于 2 天消耗预警。客户按最短可用天数提示，余额不全不合计，不计共享资金。</span>}
    {watch&&<span>{day} · 标准与全域各按赠款和非赠款汇总。首发、优质各占推广总消耗的比例见素材占比。</span>}
   </div></details>
   {rows.length?<div className="table-wrap ax-list"><table><thead><tr><th>{accounts?'投放账户 / 客户':'客户名称 / 账户数'}</th>
    {day!==end&&<th className="num">当日全域消耗<small>{shortDate(day)}</small></th>}
    <th className="num">{current?'昨日全域消耗':'所选日全域消耗'}<small>{shortDate(end)}</small></th>
    {watch&&['推广消耗','赠款消耗','非赠款消耗','素材占比'].map(label=><th key={label} className="num">{label}<small>{shortDate(day)}</small></th>)}
    <th className="num">{current?'前天消耗':'前日消耗'}<small>{shortDate(previous)}</small></th>
    <th className="num">消耗差额<small>环比</small></th>
    <th className="num">近 7 日日均</th>
    {watch&&<><th className="num">{accounts?'单户余额':'单户余额合计'}<small>{shortDate(observation)}</small></th><th className="num">可用天数<small>预警</small></th></>}
    <th className="num">本月累计</th><th className="num">操作</th></tr></thead>
   <tbody>{accounts?rows.slice(start,start+pageSize).map(a=>accountRow(a)):companies.map(clientRow)}</tbody></table>
    {accounts&&pageCount>1&&<nav className="ax-pages row" aria-label="投放账户分页">
     <small role="status">{start+1}–{Math.min(start+pageSize,rows.length)} / {rows.length} 户</small>
     <Button kind="soft" disabled={page===0} onClick={()=>changePage(page-1)}>上一页</Button>
     <Button kind="soft" disabled={page+1===pageCount} onClick={()=>changePage(page+1)}>下一页</Button>
    </nav>}</div>:<div className="empty">{pending.length?'当前范围仅有归属待核的账户。':'未找到符合条件的账户。'}<Button kind="link" onClick={clear}>重置筛选</Button></div>}
  </section></div>
}

function Daily({day,setDay,trialIds,c,goView,account,monthly,fixed,range}){
 const ids=fixed?.ids??trialIds
 const n=monthly?+day.slice(-2):7, days=dates(day,n).filter(d=>d>=FIRST_DAY), total=monthly?mtd(ids,day):cost(ids,day), report=period(ids,day,range,null,{fixedOnly:!!fixed})
 const fixedPending=fixed&&ownershipPending(fixed.day,c.id)
 const pending=date=>fixed?fixedPending||fixed.accounts.some(a=>ownershipPending(date,c.id,a.id)):ownershipPending(date,c.id,account)
 const reviewDays=days.filter(pending)
 const complete=days.filter(d=>cost(ids,d)!=null).length
 const accounting=fixed?fixed.accounts:account?c.accounts.filter(a=>a.id===account):ids.companyId?companyAccounts(ids.companyId,days):c.accounts
 const columnCost=(a,date)=>fixedPending?null:fixed?ownedSpend(a.id,date,c.id):a.byDay?a.byDay.get(date)??null:spend(a.id,date)
 function exportMonth(){
  const scope=account?'单户 '+account:fixed?'固定 '+fixed.day+' 账户':'每日归属'
  downloadCSV(monthlyCSV(c.name,scope,dates(day,n),accounting,columnCost,d=>cost(ids,d),total,pending),
    '千川月度核对-'+c.id+'-'+(account||'客户')+'-至'+day+'.csv')
 }
 return <>
 <div className="panel ax-totals">
  <div><span>{monthly?'本月累计消耗':'当日全域消耗'}</span><strong>{money(total)}</strong></div>
  <div><span>{monthly?'已覆盖日期':'消耗差额 / 环比'}</span><strong>{monthly?complete+' / '+n+' 天':<Difference amount={total} base={cost(ids,shift(day,-1))}/>}</strong></div>
  <div><span>{monthly?'日均消耗':'本月累计消耗'}</span><strong>{money(monthly?(total==null?null:Math.round(total/days.length)):mtd(ids,day))}</strong></div>
  <div><span>{range?shortDate(range.start)+' – '+shortDate(range.end)+' 返点小计':'近 7 天返点小计'}{fixed&&' · 固定账户'}</span><strong>{valueLabel(report)}</strong>{!report.missing&&<small className="sub">{report.dailyOwnership?'按每日归属 · ':''}仅增速与增量</small>}</div>
  <Button kind="primary" onClick={()=>goView('rebate',day)}><IconCalculator size={16}/>试算返点</Button>
 </div>
 {reviewDays.length>0&&<p className="ax-scope" role="status">{reviewDays.length} 天归属待核，相关日期暂不汇总。原始消耗可在客户清单按日期查看。</p>}
 {!monthly&&<Trend ids={ids} day={day} onDate={setDay}/>}
 <section className="panel">
  <div className="panel-head"><h2>{monthly?'月内逐日核对':'近 7 天明细'}</h2><span className="muted sub">{shortDate(days[0])} – {shortDate(day)} · 期内 {accounting.length} 个账户</span>
    {monthly&&<Button onClick={exportMonth}>导出月度核对表</Button>}</div>
  <div className="table-wrap ax-records"><table><thead><tr><th>业务日期</th>{accounting.length>1&&accounting.map(a=><th key={a.id} className="num ax-other">{a.name} · {a.id.slice(-4)}</th>)}<th className="num">全域消耗</th><th className="num">消耗差额 / 环比</th><th className="num">操作</th></tr></thead>
   <tbody>{[...days].reverse().map(date=>{const amount=cost(ids,date);return <tr key={date}><td>{displayDay(date)}</td>
   {accounting.length>1&&accounting.map(a=><td key={a.id} className="num ax-other">{money(columnCost(a,date))}</td>)}
   <td className="num">{pending(date)?<Tag tone="amber">归属待核</Tag>:<b>{money(amount)}</b>}</td><td className="num"><Difference amount={amount} base={cost(ids,shift(date,-1))}/></td>
   <td className="num"><Button kind="link" onClick={()=>goView(monthly?'daily':'rebate',date)}>{monthly?'查日耗':'试算返点'}</Button></td></tr>})}</tbody></table></div>
 </section>
 {complete<days.length&&<p className="sub">“—” 表示缺少完整数据或当期归属不同，未按零消耗计算。</p>}
 {!fixed&&!account&&ids.companyId&&<p className="sub">按每日账户归属汇总。转户前后的消耗分别计入当日所属客户，其他客户名下的金额显示“—”。</p>}
 {monthly&&<p className="sub">{account&&'仅统计所选账户归属当前客户的日期。'}缺报时不补零，此页仅核对，不执行月结。</p>}
 </>
}
export function Ads({openDesk,session,route,day,setDay,go,directory,update,rates,setRates,range,setRange,adPriority,setAdPriority,directoryTabsInHeader}){
 const c=clients.find(c=>c.id===route.client)
 if(route.client&&(!c||route.account&&!c.accounts.some(a=>a.id===route.account)))return <section className="stack">
   <div className="page-heading"><h1>客户与广告</h1><DayPick day={day} setDay={setDay}/></div>
   <div className="panel empty">所选日期没有该客户或账户的归属记录，请选择其他日期。<Button kind="link" onClick={()=>go({page:'ads'})}>返回客户清单</Button></div>
 </section>
 const monitor=session?.desk_access?.includes('/api/ad-monitor')?context=>openDesk('ad-monitor',{through:day,...context}):null
 const canCompare=!!(monitor&&session?.role==='admin'&&!session.ad_scoped&&session.desk_access.includes('/api/sales-desk'))
 const localEvidence=session?.localContext==='acceptance'&&!session?.full_suite&&session?.modules==null
 if(!c&&session?.localContext==='acceptance'&&!accountList.length&&!pendingAccounts(day).length)return <section className="stack">
   <div className="page-heading"><h1>客户与广告</h1><DayPick day={day} setDay={setDay}/></div>
   <section className="panel"><div className="panel-head"><h2>广告账户</h2></div>
     <div className="panel-body"><p>{!session.agent_feed?'这份本地账套尚未连接千川账户快照。':'所选日期没有千川账户数据。'}</p>
      <p className="sub">{!session.agent_feed?'未导入，不等于当日零消耗。':'选日期切换；缺报不补零，余额也不能据此判定。'}</p>
      <div className="row">
        {session.agent_feed&&LAST_DAY&&day!==LAST_DAY&&<Button kind="soft" onClick={()=>setDay(LAST_DAY)}>查看最近日报 {LAST_DAY}</Button>}
        {monitor&&!directoryTabsInHeader&&<Button kind="soft" onClick={()=>openDesk('ad-monitor')}>打开余额预警</Button>}
      </div></div>
   </section>
   {localEvidence&&canCompare&&day&&route.view!=='accounts'&&!directory.customer&&!directory.q?.trim()&&!directory.activeOnly&&
     <StandaloneMaterials day={day} today={session.today}/>}
 </section>
 if(!c)return <>
  {session?.localContext==='acceptance'&&<p className="sub">
    {adCapture(day)?<>{day} · 北京时间 {adCapture(day)} · 已核标准和全域消耗，赠款拆分及余额待核。</>:
      <>千川账户快照 {FIRST_DAY} 至 {LAST_DAY} · 仅含全域消耗，未取得的分项不按零显示。</>}
    {day!==session.today&&session.today&&<Button kind="link" onClick={()=>setDay(session.today)}>回到今天</Button>}
  </p>}
  <AdDirectory canCompare={canCompare} localEvidence={localEvidence} today={session?.today} {...{monitor,route,day,setDay,go,directory,update,adPriority,setAdPriority,directoryTabsInHeader}}/>
 </>
 const {account='',view='daily'}=route
 const ids=account?[account]:idsOf(c)
 const fixed=!account&&ids.companyId&&route.fixedDay&&view!=='rebate'?fixedCompany(c.id,route.fixedDay):null
 const key=c.id+'-'+account, goView=(v,d)=>go({...route,view:v,fixedDay:v==='rebate'?undefined:fixed?.day},d)
 return <div className="stack ad-root">
  <div className="ax-crumb"><button onClick={()=>go({page:'ads',view:route.origin||'clients',restore:route.scroll})}><IconArrowLeft size={15}/>客户与广告</button><IconChevronRight size={14}/>{c.name}</div>
  <div className="page-heading ax-detail"><div className="row">
  <span className={'client-logo '+c.id}>{c.name[0]}</span>
  <label className="ax-client"><select value={c.id} aria-label="选择客户" onChange={e=>go({...route,client:e.target.value,account:'',fixedDay:undefined})}>{clients.map(x=><option key={x.id} value={x.id}>{x.name}</option>)}</select><IconChevronDown size={17}/></label>
  <select className="ax-which" aria-label="选择投放账户" value={account} onChange={e=>go({...route,account:e.target.value,fixedDay:undefined})}><option value="">{fixed?'固定对比 '+fixed.accounts.length+' 户':'全部账户（当日 '+c.accounts.length+' 户）'}</option>{c.accounts.map(a=><option key={a.id} value={a.id}>{a.name} · {a.id.slice(-4)}</option>)}</select>
  </div><DayPick day={day} setDay={setDay} label="核对截止日"/></div>
  {monitor&&<div className="row">
    <Button kind="soft" onClick={()=>monitor({account,client:c.name,companyId:c.id})}>余额预警与报表</Button>
    {account&&session?.desk_access?.includes('/api/collection-desk')&&<Button onClick={()=>openDesk('collection-desk',{client:c.name,account,initial:'split',initialDay:day})}>核对回款分配</Button>}
  </div>}
  <Tabs label="客户业务" options={views} value={view} onChange={goView}/>
  {ids.companyId&&view!=='rebate'&&<div className="row">
   <div className="seg" role="group" aria-label="消耗统计范围">
    <button aria-pressed={!fixed} onClick={()=>fixed&&go({...route,fixedDay:undefined})}>按每日归属</button>
    <button aria-pressed={!!fixed} disabled={!fixed&&ownershipPending(day,c.id)} onClick={()=>!fixed&&go({...route,fixedDay:day})}>仅比较当前账户</button>
   </div>
   {fixed&&<span className="muted sub">固定 {fixed.day} 所属的 {fixed.accounts.length} 户。跨客户或缺报显示“—”。返点仅比较固定账户。</span>}
  </div>}
  {view==='rebate'?<Rebate key={key+day} ids={ids} day={day} setDay={setDay}
    contractClient={session?.can_manage_contracts?c:null} pct={rates[key]} setPct={value=>setRates(old=>({...old,[key]:value}))}
    range={range} setRange={setRange}/>:<Daily trialIds={ids} {...{day,setDay,c,goView,account,fixed,range}} monthly={view==='month'}/>}
 </div>
}
