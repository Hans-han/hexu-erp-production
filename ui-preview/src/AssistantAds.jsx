import React,{useState} from 'react'
import {post,useRead} from './liveApi.js'
import {comparisonWindow,monitorIndex,completeSum} from './adRunway.js'
import {accountsOn,adCapture,coverage,shift} from './liveModel.js'
import {rankClients} from './assistantAds.js'
import {money} from './ui.jsx'
import Grid from './ReportGrid.jsx'
import {StandaloneMaterials} from './AdMaterials.jsx'
import {beijingToday} from './brandWeeks.js'

const amount=v=>Number.isSafeInteger(v)?money(v):'待核'
const ratio=v=>Number.isSafeInteger(v)?(v/100).toFixed(2)+'%':'待核'

function proofRow(c){
 if(c?.amount==null)return null
 const parts=c.parts.map(({a,detail:d})=>[a.id,a.name,d.total_cents,d.standard_cents,d.grant_cents,
  d.non_grant_cents,d.standard_grant_cents,d.standard_non_grant_cents,d.promotion_cents,d.first_cents,d.quality_cents])
 parts.sort(([a],[b])=>a<b?-1:a>b?1:0)
 return [c.id,c.name,c.amount,c.full.total,c.standard.total,c.firstBps,c.qualityBps,c.grant,c.paid,parts]
}

// A compact snapshot check keeps 100-client exports under the chat request limit.
// It conveys no authority. The server rebuilds the ranking and every amount.
export async function adExcelQuery({day,limit,cents,customer,compare},today,matched,ranked,week){
 const input=[day,today,limit,cents,customer,compare,matched,ranked.map(c=>[proofRow(c),compare?proofRow(week.get(c.id)):null])]
 const bytes=new TextEncoder().encode(JSON.stringify(input))
 const result=await crypto.subtle.digest('SHA-256',bytes)
 const proof=Array.from(new Uint8Array(result),n=>n.toString(16).padStart(2,'0')).join('')
 return {batch:'ad_excel',day,limit,cents,customer,compare,proof}
}

function ExcelDownload({q,now,matched,ranked,week,waiting}){
 const [busy,setBusy]=useState(false),[message,say]=useState('')
 const request=React.useRef()
 React.useEffect(()=>()=>request.current?.abort(),[])
 async function save(){
  if(request.current||waiting)return
  const controller=request.current=new AbortController()
  const {signal}=controller
  setBusy(true);say('')
  try{
   const payload=await adExcelQuery(q,now,matched,ranked,week)
   if(signal.aborted)return
   const {name,content}=await post('/api/agent/chat',payload,{signal})
   if(signal.aborted)return
   const data=Uint8Array.from(atob(content),c=>c.charCodeAt(0))
   const link=document.createElement('a')
   link.href=URL.createObjectURL(new Blob([data],{type:'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet'}))
   link.download=name;link.click()
   setTimeout(()=>URL.revokeObjectURL(link.href),30000)
   say('已生成 '+name)
  }catch(e){
   if(!signal.aborted)say(e.status===409?'广告快照或归属已变化，请刷新后重试。':e.message||'生成失败，请稍后重试。')
  }finally{
   request.current=null
   if(!signal.aborted)setBusy(false)
  }
 }
 return <div><button type="button" className="ac-chip" disabled={busy||waiting} onClick={save}>
  {busy?'核对并生成中…':waiting?'正在核对上周同期…':'下载排行 Excel · '+ranked.length+' 家'}
 </button>{message&&<small role="status">{message}</small>}</div>
}

function CollectionStatus(){
 const [info,show]=useState(null)
 React.useEffect(()=>{
  const ticket=new AbortController()
  post('/api/agent/chat',{batch:'ad_status'},{signal:ticket.signal})
   .then(r=>{if(!ticket.signal.aborted)show(r)})
   .catch(()=>{if(!ticket.signal.aborted)show({state:'unavailable'})})
  return ()=>ticket.abort()
 },[])
 if(!info)return null
 const status={current:'另有小时预览 · '+info.verified+' / '+info.requested+' 户 · '+info.age_minutes+' 分钟前，仅作参考',
  stale:'小时预览过期',missing:'小时预览未到',unconfigured:'未启用小时采集',unavailable:'小时预览不可用'}
 return <small className="ac-collection">{status[info.state]||status.unavailable} · 排行按已核快照统计</small>
}
function AdSubscription({session,time,navigate}){
 const path='/api/report-delivery'
 const canEdit=session.desk_access?.includes(path)&&session.desk_writes?.includes(path)
 return <div className="ac-batch ac-proposal">
  <div><b>每天 {time} 起 · 个人飞书</b><small>前一天有权限的全部账户，含标准和全域推广。排行和筛选条件不随订阅发送。</small>
   <small>{session.localContext==='acceptance'?'本机仅预览，未保存或发送。':canEdit?'核对后确认保存生效。':'此账号暂不能更改订阅。'}</small></div>
  {session.localContext!=='acceptance'&&canEdit&&<button onClick={()=>navigate({page:'feishu',reportTime:time})}>核对订阅</button>}
 </div>
}
function useMonitor(day,today,enabled=true){
 const period=comparisonWindow(day,today)
 const r=useRead(enabled?'/api/ad-monitor?'+new URLSearchParams({kind:'monitor',day:period.observation}):'',{auto:true})
 return {index:enabled&&!r.error&&!r.stale?monitorIndex(r.data,period):null,loading:enabled&&r.loading}
}
export default function AssistantAds({query:q,session,navigate,ask}){
 const today=beijingToday(),day=q.day,prior=shift(day,-7),now=day===today
 const [focus,setFocus]=useState('')
 const [table,toggle]=useState(false)
 const monitor=useMonitor(day,today),then=useMonitor(prior,today,q.compare)
 const {ranked,all,matched,unverified}=rankClients(accountsOn(day),monitor.index,now,q)
 const week=new Map(q.compare?rankClients(accountsOn(prior),then.index,false,q).all.map(r=>[r.id,r]):[])
 const selected=ranked.find(c=>c.id===focus)
 const missing=coverage(day)
 const reported=all.filter(c=>c.amount!=null)
 const heading=q.customer?'客户 · '+q.customer:'客户消耗排行'
 const scope=q.cents==null?'':' · 高于 '+money(q.cents)
 const evidence=q.tags&&session.localContext==='acceptance'&&!session.full_suite&&session.desk_access?.includes('/api/sales-desk')&&!q.customer&&q.cents==null
 const peak=ranked[0]?.amount||1
 const compare=c=>amount(week.get(c.id)?.amount)
 const noRatios=ranked.length>0&&ranked.every(c=>c.firstBps==null&&c.qualityBps==null)
 const visible=ranked.map(c=>[c.name,c.amount/100,c.full.total/100,c.standard.total/100,ratio(c.firstBps),ratio(c.qualityBps),amount(c.grant),amount(c.paid),...(q.compare?[compare(c)]:[])])
 return <div className="ac-ad">
 <header><div><h2>{heading}</h2><small>{day} · 北京时间 · {adCapture(day)||(now?'今日快照，非全天':'按业务日')}{scope}</small></div>
 <button className="ac-chip" onClick={()=>ask(q.compare?'取消对比':'跟上周同期对比')}>{q.compare?'取消对比':'对比上周同期'}</button></header>
 {now&&<CollectionStatus/>}
 {q.reportTime&&<AdSubscription session={session} time={q.reportTime} navigate={navigate}/>}
 {monitor.loading?<p role="status">正在逐户核对推广金额…</p>:<>
 <div className="ac-stats">{[['已核推广小计',amount(completeSum(reported.map(c=>c.amount)))],['标准推广',amount(completeSum(reported.map(c=>c.standard.total)))],['全域推广',amount(completeSum(reported.map(c=>c.full.total)))],['已核客户',reported.length+' / '+all.length]].map(([key,v])=><div key={key}><small>{key}</small><strong>{v}</strong></div>)}</div>
 <p className="ac-note">排行按标准＋全域排序，顶部汇总{q.customer?'该客户':'全部已核客户'}。{unverified.length>0&&unverified.length+' 家未对平，未参与排名。'}{(missing.mismatches||missing.unmapped||missing.absent)?'另有归属或上报待核的账户。':''}</p>
 {!ranked.length?<p className="ac-warning">{!all.length?'该日期或客户暂无已归属的账户数据。':!reported.length?'缺少同日标准或全域数据，暂不排名。':'没有超过当前消耗门槛的客户。'}</p>:<>
 {noRatios&&<small>客户级素材占比待核。{evidence?'下方可查全库首发、优质素材。':''}</small>}
 <header><strong>前 {ranked.length} 家 · 符合条件 {matched} 家</strong><button className="ac-chip" onClick={()=>toggle(!table)}>{table?'切换排行':'查看明细表'}</button></header>
 {table?<Grid headers={['客户','推广总额（元）','全域（元）','标准（元）','首发占比','优质占比','赠款','非赠款',...(q.compare?['上周同期']:[])]} rows={visible} onRow={i=>setFocus(ranked[i].id)}/>:
 <div className="ac-ranking">{ranked.map((c,i)=><button key={c.id} aria-pressed={focus===c.id} onClick={()=>setFocus(c.id===focus?'':c.id)}>
  <b>{i+1}</b><span>{c.name}<i style={{width:100*c.amount/peak+'%'}}/>{!noRatios&&<small>首发 {ratio(c.firstBps)}　优质 {ratio(c.qualityBps)}</small>}</span>
  <strong>{money(c.amount)}{q.compare&&<small>同期 {compare(c)}</small>}</strong>
 </button>)}</div>}
 {session.role==='admin'&&!session.ad_scoped&&session.modules==null&&session.agent_feed&&session.desk_access?.includes('/api/ad-monitor')&&
  <ExcelDownload key={JSON.stringify(q)} q={q} now={now} matched={matched} ranked={ranked} week={week} waiting={q.compare&&then.loading}/>}
 {selected&&<section><header><strong>{selected.name} · {selected.parts.length} 户</strong><button className="ac-chip" onClick={()=>navigate({page:'ads',view:'accounts',client:selected.id},day)}>进入广告账户</button></header>
 <Grid rows={selected.parts.map(({a,detail:d})=>[a.name,a.id,d.standard_cents/100,d.total_cents/100,amount(d.first_cents),amount(d.quality_cents)])} headers={['账户名称','账户 ID','标准（元）','全域（元）','首发','千川优质']}/></section>}
 </>}
 {!!unverified.length&&<details><summary>未对平客户 · {unverified.length} 家</summary><Grid rows={unverified.map(c=>[c.name,c.parts.length,amount(c.reported)])} headers={['客户','账户数','已报全域']}/></details>}
 <small>仅在同户、同日、同口径时显示占比。赠款拆分冲突保留待核。{q.compare?'同期为 '+prior+'，按当日归属核算。':''}</small>
 </>}
 {evidence&&<section><p className="ac-note">以下为全库独立参考，不拆分给排名客户。</p><StandaloneMaterials key={day+q.metric} day={day} dedicated today={today} initialMetric={q.metric}/></section>}
 </div>
}
