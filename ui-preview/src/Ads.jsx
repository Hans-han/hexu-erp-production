import React,{useEffect,useState} from 'react'
import {IconArrowLeft,IconArrowRight,IconSearch,IconChevronRight,IconChevronDown,IconInfoCircle,IconChartBar,IconCalculator,IconCalendarMonth} from '@tabler/icons-react'
import {Tabs,Tag,DayPick,Button,money,shortDate} from './ui.jsx'
import {clients,FIRST_DAY,shift,spend} from './model.js'
import {idsOf,cost,growth,period,dates,mtd,accountList} from './reporting.js'
import {Trend,clientRoute,Change,ClientName} from './Overview.jsx'
import {Rebate} from './Rebate.jsx'
import {adDirectory} from './adDirectory.js'
import {companyAccounts,ownedSpend} from './liveModel.js'
import {fixedCompany} from './liveReporting.js'
import {monthlyCSV,downloadCSV} from './adMonitorRows.js'
import {useRead} from './liveApi.js'
import {accountRunway,clientRunway,comparisonWindow,completeSum,formatDays,monitorIndex,spendDifference} from './adRunway.js'
import {prioritizeDirectory} from './adPriority.js'
import AdPriorityButton from './AdPriorityButton.jsx'
import './ads.css'

const views=[['daily','日耗明细'],['rebate','返点试算'],['month','月度核对']]
const displayDay=d=>shortDate(d)+' · '+['周日','周一','周二','周三','周四','周五','周六'][new Date(d+'T00:00Z').getUTCDay()]
const valueLabel=r=>r.missing?'资料不全':r.zeroBase?'两种试算':money(r.bonus)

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

function AdDirectory({monitor,today,day,setDay,go,route,directory,update,adPriority,setAdPriority}){
 const {q,open,activeOnly}=directory, accounts=route.view==='accounts'
 const matches=adDirectory(day,q,activeOnly)
 const windowDays=comparisonWindow(day,today)
 const {observation,end,previous,current}=windowDays
 const watch=Boolean(monitor&&today&&observation)
 const result=useRead(watch?'/api/ad-monitor?'+new URLSearchParams({kind:'monitor',day:observation}):'')
 const balances=watch?monitorIndex(result.data,windowDays):null
 useEffect(()=>{
  if(!watch)return
  const refresh=()=>result.retry()
  window.addEventListener('hexu:ad-balance',refresh)
  return ()=>window.removeEventListener('hexu:ad-balance',refresh)
 },[watch,result.retry])
 const recent=dates(end,7)
 const currentLabel=(current?'昨日消耗':'所选日消耗')+' '+shortDate(end)
 const previousLabel=(current?'前天消耗':'前日消耗')+' '+shortDate(previous)
 const snapshots=new Map()
 function snapshot(a,client){
  if(!snapshots.has(a.id)){
   const daily=recent.map(date=>spend(a.id,date))
   snapshots.set(a.id,{daily,runway:balances&&accountRunway(balances.get(a.id),a,client.id,daily)})
  }
  return snapshots.get(a.id)
 }
 const {rows,companies}=watch&&adPriority?prioritizeDirectory(matches,a=>{
  const {daily,runway}=snapshot(a,a.client)
  return {spend:daily[6],balance:runway?.balance}
 }):matches
 function numbers(c,group,stats,account=null){
  const ids=group===c.accounts?idsOf(c):group?.map(a=>a.id)
  const daily=account?snapshot(account,c).daily:recent.map(date=>cost(ids,date))
  const amount=daily[6],base=daily[5],total=completeSum(daily)
  const runway=!balances?null:account?snapshot(account,c).runway:
    clientRunway(group.map(a=>snapshot(a,c).runway),total!=null&&stats.today!=null)
  return <>
   {day!==end&&<td className="num" data-label="当日消耗">{money(stats.today)}</td>}
   <td className="num" data-label={currentLabel}><b>{money(amount)}</b></td>
   <td className="num" data-label={previousLabel}>{money(base)}</td>
   <td className="num" data-label="消耗差额 / 环比"><Difference amount={amount} base={base}/></td>
   <td className="num" data-label="近 7 日日均">{money(total==null?null:Math.round(total/7))}</td>
   {watch&&<><td className="num" data-label={account?'单户余额':'单户余额合计'}>{money(runway?.balance)}</td>
    <td className="num" data-label="可用天数 / 预警"><Runway value={runway} group={!account}/></td></>}
   <td className="num" data-label="本月累计">{money(stats.month)}</td>
  </>
 }
 const filterKey=`${day}|${q}|${activeOnly?1:0}`
 const [closed,setClosed]=useState({key:'',ids:[]})
 const closedIds=closed.key===filterKey?closed.ids:[]
 const hasPartial=!accounts&&companies.some(c=>c.matches.length<c.accounts.length)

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

 function accountRow(a,sub=false){
  const v=spend(a.id,day)
  return <tr className={sub?'ads-sub':''} key={a.id}>
   <td><button className="account-link" onClick={()=>detail(a.client,'daily',a.id)}>{a.name}<small>{a.id}</small></button>
    {!sub&&<small>{a.client.name}</small>}</td>
   {numbers(a.client,null,{today:v,month:mtd([a.id],day)},a)}
   <td className="num">{accountActions(a.client,a.id)}</td></tr>
 }

 function clientRow(c){
  const total=c.accounts.length, matchedCount=c.matches.length, partial=matchedCount<total
  const expanded=partial?!closedIds.includes(c.id):open.includes(c.id)
  return <React.Fragment key={c.id}>
   <tr><td><div className="row"><button className="ax-expand" aria-label={(expanded?'收起':'展开')+c.name+'账户'} aria-expanded={expanded} onClick={()=>toggleClient(c.id,partial,expanded)}>{expanded?<IconChevronDown size={15}/>:<IconChevronRight size={15}/>}</button>
    <ClientName client={c} onClick={()=>detail(c,'daily','')}/></div>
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
  update({q:'',open:[],activeOnly:false})
  setClosed({key:'',ids:[]})
 }

 return <div className="stack ad-root">
  <div className="page-heading"><h1>客户与广告</h1><div className="row">{monitor&&<Button kind="soft" onClick={()=>monitor({})}>余额预警与报表</Button>}<DayPick day={day} setDay={setDay}/></div></div>
  <Tabs options={[['clients','客户清单'],['accounts','投放账户']]} value={accounts?'accounts':'clients'} onChange={view=>go({page:'ads',view})}/>
  <section className="panel">
   <div className="panel-head ax-filter"><label className="ax-query"><IconSearch size={17}/><input type="search" placeholder="筛选客户、投放名称或账户 ID" aria-label="筛选客户与账户" value={q} onChange={e=>update({q:e.target.value})} onKeyDown={selectMatch}/></label>
   {watch&&<AdPriorityButton active={adPriority} onChange={setAdPriority} date={end}/>}
   <label className="ax-active"><input type="checkbox" checked={activeOnly} onChange={e=>update({activeOnly:e.target.checked})}/>仅看当日有消耗</label>
   <span className="ax-meta">{(q||activeOnly)?'匹配 ':''}{companies.length} 家客户 · {rows.length} 个账户</span>
   {(q||activeOnly)&&<Button kind="link" onClick={clear}>查看全部 {accountList.length} 户</Button>}</div>
   {hasPartial&&<div className="ax-scope"><IconInfoCircle size={15}/><span>客户合计包含全部账户。展开后仅列出符合筛选条件的账户。</span></div>}
   <div className="ax-period">
    <span>消耗差额 = {end} − {previous}。近 7 日日均按 {windowDays.start} 至 {end} 计算，缺报不补零。</span>
    {watch&&<span>{observation} {current?'单户余额':'历史单户余额'} · 低于 2 天消耗预警。客户按最短可用天数提示，余额不全不合计，不计共享资金。</span>}
    {watch&&<div role="status">{result.loading?'正在核对单户余额…':!balances?(result.error||'监控日期或数据异常，请重新读取。'):''}
      <Button kind="link" disabled={result.loading} onClick={result.retry}>刷新余额</Button></div>}
   </div>
   {rows.length?<div className="table-wrap ax-list"><table><thead><tr><th>{accounts?'投放账户 / 客户':'客户名称 / 账户数'}</th>
    {day!==end&&<th className="num">当日消耗<small>{shortDate(day)}</small></th>}
    <th className="num">{current?'昨日消耗':'所选日消耗'}<small>{shortDate(end)}</small></th>
    <th className="num">{current?'前天消耗':'前日消耗'}<small>{shortDate(previous)}</small></th>
    <th className="num">消耗差额<small>环比</small></th>
    <th className="num">近 7 日日均</th>
    {watch&&<><th className="num">{accounts?'单户余额':'单户余额合计'}<small>{shortDate(observation)}</small></th><th className="num">可用天数<small>预警</small></th></>}
    <th className="num">本月累计</th><th className="num">操作</th></tr></thead>
   <tbody>{accounts?rows.map(a=>accountRow(a)):companies.map(clientRow)}</tbody></table></div>:<div className="empty">未找到符合条件的账户。<Button kind="link" onClick={clear}>重置筛选</Button></div>}
  </section></div>
}

function Daily({day,setDay,trialIds,c,goView,account,monthly,fixed,range}){
 const ids=fixed?.ids??trialIds
 const n=monthly?+day.slice(-2):7, days=dates(day,n).filter(d=>d>=FIRST_DAY), total=monthly?mtd(ids,day):cost(ids,day), report=period(trialIds,day,range)
 const complete=days.filter(d=>cost(ids,d)!=null).length
 const accounting=fixed?fixed.accounts:account?c.accounts.filter(a=>a.id===account):ids.companyId?companyAccounts(ids.companyId,days):c.accounts
 const columnCost=(a,date)=>fixed?ownedSpend(a.id,date,c.id):a.byDay?a.byDay.get(date)??null:spend(a.id,date)
 function exportMonth(){
  const scope=account?'单户 '+account:fixed?'固定 '+fixed.day+' 账户':'每日归属'
  downloadCSV(monthlyCSV(c.name,scope,dates(day,n),accounting,columnCost,d=>cost(ids,d),total),
    '千川月度核对-'+c.id+'-'+(account||'客户')+'-至'+day+'.csv')
 }
 return <>
 <div className="panel ax-totals">
  <div><span>{monthly?'本月累计消耗':'当日全域消耗'}</span><strong>{money(total)}</strong></div>
  <div><span>{monthly?'已覆盖日期':'消耗差额 / 环比'}</span><strong>{monthly?complete+' / '+n+' 天':<Difference amount={total} base={cost(ids,shift(day,-1))}/>}</strong></div>
  <div><span>{monthly?'日均消耗':'本月累计消耗'}</span><strong>{money(monthly?(total==null?null:Math.round(total/days.length)):mtd(ids,day))}</strong></div>
  <div><span>{range?shortDate(range.start)+' – '+shortDate(range.end)+' 返点':'近 7 天返点试算'}{fixed&&' · 完整归属'}</span><strong>{valueLabel(report)}</strong></div>
  <Button kind="primary" onClick={()=>goView('rebate',day)}><IconCalculator size={16}/>试算返点</Button>
 </div>
 {!monthly&&<Trend ids={ids} day={day} onDate={setDay}/>}
 <section className="panel">
  <div className="panel-head"><h2>{monthly?'月内逐日核对':'近 7 天明细'}</h2><span className="muted sub">{shortDate(days[0])} – {shortDate(day)} · 期内 {accounting.length} 个账户</span>
    {monthly&&<Button onClick={exportMonth}>导出月度核对表</Button>}</div>
  <div className="table-wrap ax-records"><table><thead><tr><th>业务日期</th>{accounting.length>1&&accounting.map(a=><th key={a.id} className="num ax-other">{a.name} · {a.id.slice(-4)}</th>)}<th className="num">全域消耗</th><th className="num">消耗差额 / 环比</th><th className="num">操作</th></tr></thead>
   <tbody>{[...days].reverse().map(date=>{const amount=cost(ids,date);return <tr key={date}><td>{displayDay(date)}</td>
   {accounting.length>1&&accounting.map(a=><td key={a.id} className="num ax-other">{money(columnCost(a,date))}</td>)}
   <td className="num"><b>{money(amount)}</b></td><td className="num"><Difference amount={amount} base={cost(ids,shift(date,-1))}/></td>
   <td className="num"><Button kind="link" onClick={()=>goView(monthly?'daily':'rebate',date)}>{monthly?'查日耗':'试算返点'}</Button></td></tr>})}</tbody></table></div>
 </section>
 {complete<days.length&&<p className="sub">“—” 表示缺少完整数据或当期归属不同，未按零消耗计算。</p>}
 {!fixed&&!account&&ids.companyId&&<p className="sub">按每日账户归属汇总。转户前后的消耗分别计入当日所属客户，其他客户名下的金额显示“—”。</p>}
 {monthly&&<p className="sub">{account&&'仅统计所选账户归属当前客户的日期。'}缺报时不补零，此页仅核对，不执行月结。</p>}
 </>
}
export function Ads({openDesk,session,route,day,setDay,go,directory,update,rates,setRates,range,setRange,adPriority,setAdPriority}){
 const c=clients.find(c=>c.id===route.client)
 if(route.client&&(!c||route.account&&!c.accounts.some(a=>a.id===route.account)))return <section className="stack">
   <div className="page-heading"><h1>客户与广告</h1><DayPick day={day} setDay={setDay}/></div>
   <div className="panel empty">所选日期没有该客户或账户的归属记录，请选择其他日期。<Button kind="link" onClick={()=>go({page:'ads'})}>返回客户清单</Button></div>
 </section>
 const monitor=session?.desk_access?.includes('/api/ad-monitor')?context=>openDesk('ad-monitor',{through:day,...context}):null
 if(!c)return <AdDirectory today={session?.today} {...{monitor,route,day,setDay,go,directory,update,adPriority,setAdPriority}}/>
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
    <Button kind="soft" onClick={()=>monitor({account,client:c.name})}>余额预警与报表</Button>
    {account&&session?.desk_access?.includes('/api/collection-desk')&&<Button onClick={()=>openDesk('collection-desk',{client:c.name,account,initial:'split',initialDay:day})}>核对回款分配</Button>}
  </div>}
  <Tabs label="客户业务" options={views} value={view} onChange={goView}/>
  {ids.companyId&&view!=='rebate'&&<div className="row">
   <div className="seg" role="group" aria-label="消耗统计范围">
    <button aria-pressed={!fixed} onClick={()=>fixed&&go({...route,fixedDay:undefined})}>按每日归属</button>
    <button aria-pressed={!!fixed} onClick={()=>!fixed&&go({...route,fixedDay:day})}>仅比较当前账户</button>
   </div>
   {fixed&&<span className="muted sub">固定 {fixed.day} 所属的 {fixed.accounts.length} 户。跨客户或缺报显示“—”。返点仍按完整归属校验。</span>}
  </div>}
  {view==='rebate'?<Rebate key={key+day} ids={ids} day={day} setDay={setDay}
    contractClient={session?.can_manage_contracts?c:null} pct={rates[key]} setPct={value=>setRates(old=>({...old,[key]:value}))}
    range={range} setRange={setRange}/>:<Daily trialIds={ids} {...{day,setDay,c,goView,account,fixed,range}} monthly={view==='month'}/>}
 </div>
}
