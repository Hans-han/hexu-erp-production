import React from 'react'
import {createRoot} from 'react-dom/client'
import './styles.css'
import {App,loadAdReports} from './LiveApp.jsx'
import {api,bindSession,post} from './liveApi.js'

import {hasModule,workspaceSession} from './moduleAccess.js'
import {initializeAds} from './liveModel.js'
import {MINUTE, scheduleRead, setReadGuard, markStale} from './readCycle.js'
import './live.css'
import './workspace.css'
import './localFilters.css'
import './interfaceLayout.css'
import './workbenchV2.css'

const root=createRoot(document.getElementById('root'))
let ended=false
let identity=null, stopAds, syncWorkspace, verifying, checked=0
function message(text,login=false){
  root.render(<main className="live-start panel"><h1>禾序 ERP · 工作台</h1>
    <p role="status">{text}</p>
    {login&&<a href="/">重新登录</a>}
    {!login&&<button className="btn btn-primary" onClick={()=>location.reload()}>重试</button>}
  </main>)
}
function expire(){
  if(ended)return
  ended=true
  stopAds?.()
  bindSession(null)
  initializeAds(null,identity?.today)
  message('登录已过期或访问权限发生变化，请重新登录。',true)
}
function allowed(s){
  return s?.authenticated===true && s.ai_reader!==true && (s.agent_pilot===true&&s.demo===true || s.demo===false&&!s.ad_scoped)
    && ['admin','viewer','finance','operations','editor','sales'].includes(s.role) && !!s.username && /^\d{4}-\d{2}-\d{2}$/.test(s.today)
}
window.addEventListener('hexu:expired',expire)
window.addEventListener('pageshow',e=>{if(e.persisted)location.reload()})
async function checkSession(){
  try{
    const s=await api('/api/session')
    if(!allowed(s)||s.history_access!==identity.history_access||s.full_suite!==identity.full_suite||s.agent_pilot!==identity.agent_pilot||s.unified_admin!==identity.unified_admin||JSON.stringify(s.modules)!==JSON.stringify(identity.modules)||s.username!==identity.username||s.role!==identity.role||s.can_read_products!==identity.can_read_products||s.can_write_products!==identity.can_write_products||s.can_refresh_stock!==identity.can_refresh_stock||s.can_plan_stock!==identity.can_plan_stock||s.can_edit_groups!==identity.can_edit_groups||s.agent_feed!==identity.agent_feed||s.can_manage_contracts!==identity.can_manage_contracts||JSON.stringify(s.desk_access)!==JSON.stringify(identity.desk_access)||JSON.stringify(s.desk_writes)!==JSON.stringify(identity.desk_writes)||s.csrf!==identity.csrf)return expire()
    if(ended)return false
    syncWorkspace?.(s)
    checked=Date.now()
    markStale(checkSession,false)
    return !ended
  }catch(e){
    if(e.status===401||e.status===403)expire()
    else markStale(checkSession,true)
    return false
  }
}
function verify(force=false){
  if(!identity||ended||document.hidden)return false
  if(verifying)return verifying
  if(!force&&Date.now()-checked<4000)return true
  verifying=checkSession().finally(()=>{verifying=null})
  return verifying
}
setReadGuard(verify)
document.addEventListener('visibilitychange',()=>verify(true))
setInterval(verify,MINUTE)
async function start(){
  root.render(<main className="live-start panel" role="status">正在读取工作台…</main>)
  try{
    const s=await api('/api/session')
    if(!allowed(s))return expire()
    const {username,role,today,can_read_products,can_write_products,can_refresh_stock,can_plan_stock,can_edit_groups,agent_feed,can_manage_contracts}=s
    bindSession(s.csrf)
    identity={history_access:s.history_access,full_suite:s.full_suite,agent_pilot:s.agent_pilot,modules:s.modules,unified_admin:s.unified_admin,username,role,today,can_read_products,can_write_products,can_refresh_stock,can_plan_stock,can_edit_groups,agent_feed,can_manage_contracts,desk_access:s.desk_access,desk_writes:s.desk_writes,csrf:s.csrf}
    if(s.agent_pilot){
      const {EmployeeAssistant}=await import('./EmployeeAssistant.jsx')
      if(ended)return
      document.title='禾序 ERP · Agent 只读试点'
      const close=async()=>{try{await post('/api/logout',{})}finally{location.assign('/')}}
      root.render(<main className="live-start panel"><EmployeeAssistant initial="agent-pilot"
        session={{...s,localContext:'acceptance'}} day={today} close={close}/></main>)
      return
    }
    // An explicit ad deep link can fetch its code while the verified snapshot is in flight.
    // Other workspaces keep the ad module lazy.
    if(hasModule(s,'ads')&&['#ads','#brand-spend','#ad-materials'].includes(location.hash))void loadAdReports().catch(()=>{})
    let error='', snapshot=''
    if(!agent_feed||!hasModule(s,'ads'))initializeAds(null,today)
    else try{
      const payload=await api('/api/ui-preview/data/ads')
      if(ended)return
      initializeAds(payload,today)
      snapshot=JSON.stringify(payload)
    }catch(e){
      if(ended||e.status===403||e.status===401)return expire()
      initializeAds(null,today)
      error='千川日报暂时无法读取。仍可核对分销和财务。'
    }
    if(!ended){
      const {csrf,...session}=identity
      session.historyAccess=s.history_access===true
      session.realAgent=s.real_agent===true
      session.reportAutomation=s.report_automation===true
      session.localRules=s.local_rules===true
      session.stockThreshold=s.stock_threshold
      session.preferenceScope=s.preference_scope
      session.syncNotices=s.sync_notices
      session.trialSheets=s.trial_sheets
      session.localContext=session.full_suite?'':s.local_context||(['127.0.0.1','localhost'].includes(location.hostname)?'local':'')
      session.orderCalendar=s.order_calendar===true
      session.localArchive=location.hostname==='127.0.0.1'?s.local_archive:null
      if(session.full_suite)document.title='禾序 ERP · 业务工作台'
      if(session.localContext==='acceptance')document.title='禾序 ERP · 本地验收'
      session.ledgerName=({acceptance:'本地验收',sample:'演练账套',reports:'本地报表',local:'本地账套'})[session.localContext]||'正式账套'
      if(session.localContext==='acceptance'&&s.finance_rehearsal===true){
        session.financeRehearsal=true
        session.ledgerName='财务演练'
        document.title='财务演练 · 隔离副本'
      }
      let workspace=workspaceSession(session)
      const render=()=>root.render(<App session={workspace} adsError={error}/>)
      syncWorkspace=latest=>{
        const orderCalendar=latest.order_calendar===true
        if(orderCalendar===workspace.orderCalendar&&latest.today===workspace.today&&JSON.stringify(latest.sync_notices)===JSON.stringify(workspace.syncNotices))return
        workspace={...workspace,orderCalendar,today:latest.today,syncNotices:latest.sync_notices}
        render()
      }
      render()
      if(agent_feed&&hasModule(s,'ads')){
        stopAds=scheduleRead(async(signal,current)=>{
          try{
            const payload=await api('/api/ui-preview/data/ads',{signal})
            if(!current()||ended)return
            const next=JSON.stringify(payload)
            if(next!==snapshot){
              initializeAds(payload,today,{background:true})
              snapshot=next
              error=''
              render()
            }
            markStale(render,false)
          }catch(e){
            if(e.status===401||e.status===403)return expire()
            if(current()&&!ended)markStale(render,true)
          }
        },{paused:()=>!!document.querySelector('dialog[open]')})
      }
    }
  }catch{
    if(!ended)message('工作台暂时无法读取，请检查网络或重新登录。',true)
  }
}
start()
