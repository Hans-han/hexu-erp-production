import React from 'react'
import {createRoot} from 'react-dom/client'
import './styles.css'
import {App} from './LiveApp.jsx'
import {api,bindSession} from './liveApi.js'
import {hasModule,workspaceSession} from './moduleAccess.js'
import {initializeAds} from './liveModel.js'
import './live.css'

const root=createRoot(document.getElementById('root'))
let ended=false
let identity=null
function message(text,login=false){
  root.render(<main className="live-start panel"><h1>禾序 ERP · 精简版</h1>
    <p role="status">{text}</p>
    {login&&<a href="/">打开正式站登录</a>}
    <button className="btn btn-primary" onClick={()=>location.reload()}>重新读取</button>
  </main>)
}
function expire(){
  if(ended)return
  ended=true
  bindSession(null)
  initializeAds(null,identity?.today)
  message('登录已过期或访问权限发生变化，请重新登录。',true)
}
function allowed(s){
  return s?.authenticated===true && s.ai_reader!==true && s.demo===false && !s.ad_scoped
    && ['admin','viewer','finance','operations','editor'].includes(s.role) && !!s.username && /^\d{4}-\d{2}-\d{2}$/.test(s.today)
}
window.addEventListener('hexu:expired',expire)
window.addEventListener('pageshow',e=>{if(e.persisted)location.reload()})
async function verify(){
  if(!identity||ended||document.hidden)return
  try{
    const s=await api('/api/session')
    if(!allowed(s)||s.unified_admin!==identity.unified_admin||JSON.stringify(s.modules)!==JSON.stringify(identity.modules)||s.username!==identity.username||s.role!==identity.role||s.can_read_products!==identity.can_read_products||s.can_write_products!==identity.can_write_products||s.can_refresh_stock!==identity.can_refresh_stock||s.can_plan_stock!==identity.can_plan_stock||s.can_edit_groups!==identity.can_edit_groups||s.agent_feed!==identity.agent_feed||s.can_manage_contracts!==identity.can_manage_contracts||JSON.stringify(s.desk_access)!==JSON.stringify(identity.desk_access)||JSON.stringify(s.desk_writes)!==JSON.stringify(identity.desk_writes)||s.csrf!==identity.csrf)expire()
  }catch{expire()}
}
document.addEventListener('visibilitychange',verify)
setInterval(verify,60000)
async function start(){
  root.render(<main className="live-start panel" role="status">正在读取工作台…</main>)
  try{
    const s=await api('/api/session')
    if(!allowed(s))return expire()
    const {username,role,today,can_read_products,can_write_products,can_refresh_stock,can_plan_stock,can_edit_groups,agent_feed,can_manage_contracts}=s
    bindSession(s.csrf)
    identity={modules:s.modules,unified_admin:s.unified_admin,username,role,today,can_read_products,can_write_products,can_refresh_stock,can_plan_stock,can_edit_groups,agent_feed,can_manage_contracts,desk_access:s.desk_access,desk_writes:s.desk_writes,csrf:s.csrf}
    let error=''
    if(!agent_feed||!hasModule(s,'ads'))initializeAds(null,today)
    else try{
      const payload=await api('/api/ui-preview/data/ads')
      if(ended)return
      initializeAds(payload,today)
    }catch(e){
      if(ended||e.status===403||e.status===401)return expire()
      initializeAds(null,today)
      error='千川日报暂时无法读取。仍可核对分销和财务。'
    }
    if(!ended){
      const {csrf,...session}=identity
      session.stockThreshold=s.stock_threshold
      session.preferenceScope=s.preference_scope
      session.syncNotices=s.sync_notices
      session.trialSheets=s.trial_sheets
      session.localContext=s.local_context||(['127.0.0.1','localhost'].includes(location.hostname)?'local':'')
      session.ledgerName=({sample:'演练账套',reports:'本地报表',local:'本地账套'})[session.localContext]||'正式账套'
      root.render(<App session={workspaceSession(session)} adsError={error}/>)
    }
  }catch{
    if(!ended)message('工作台暂时无法读取，请检查网络或重新登录。',true)
  }
}
start()
