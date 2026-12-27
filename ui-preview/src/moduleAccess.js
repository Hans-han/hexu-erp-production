// The server supplies a role ceiling and an optional per-user allowlist.
export function hasModule(session,key){
  return session?.modules==null || (Array.isArray(session.modules)&&session.modules.includes(key))
}

// The effective role comes from the authenticated server session, never the login name.
export function unifiedAdmin(session){
  return session?.unified_admin===true && session.role==='admin' && !session.ad_scoped && !session.ai_reader
}

export function restrictedPreview(session){
  return session?.username?.toLowerCase()==='preview' && !unifiedAdmin(session)
}

// Shared access covers the business desks. Feishu still requires a personal identity.
export function sharedAdmin(session){
  return unifiedAdmin(session) && session.username?.toLowerCase()==='preview'
}

export function canViewLogistics(session){
  return (session?.full_suite||session?.localContext==='acceptance') && session.role==='admin' &&
    !session.ad_scoped && !session.ai_reader && !restrictedPreview(session) &&
    session.modules==null && !!session.desk_access?.includes('/api/sales-desk')
}

const desks={
  '/api/sales-desk':'sales','/api/collection-desk':'collection',
  '/api/ad-monitor':'ads','/api/report-delivery':'feishu'
}
export function workspaceSession(session){
  if(session.modules==null)return session
  const filter=paths=>paths?.filter(path=>hasModule(session,desks[path])&&
    (path!=='/api/report-delivery'||hasModule(session,'ads')))
  return {...session,agent_feed:session.agent_feed&&hasModule(session,'ads'),
    desk_access:filter(session.desk_access),desk_writes:filter(session.desk_writes)}
}

export function canVisit(session,r){
  if(r.page==='distribution')return session.localContext==='acceptance'&&!session.full_suite&&!session.ad_scoped&&!session.ai_reader&&session.username?.toLowerCase()!=='preview'&&['admin','sales'].includes(session.role)&&['sales','my_clients','my_quotes'].every(k=>hasModule(session,k))&&!!session.desk_access?.includes('/api/sales-desk')
  if(r.page==='auto-review')return !session.financeRehearsal&&session.localContext==='acceptance'&&!session.full_suite&&!session.ad_scoped&&!session.ai_reader&&
    (session.role==='sales'&&canVisit(session,{page:'crosscheck'})&&hasModule(session,'sales')||canVisit(session,{page:'structure'}))
  if(r.page==='exceptions')return !session.financeRehearsal&&canVisit(session,{page:'structure'})
  if(r.page==='structure')return session.username==='localadmin'&&session.localContext==='acceptance'&&!session.full_suite&&canVisit(session,{page:'suite'})
  if(session.role==='sales'&&r.page==='trade'&&r.view==='performance'&&!hasModule(session,'performance'))return false
  if(r.page==='suite')return canViewLogistics(session) && !!session.agent_feed && !!session.desk_access?.includes('/api/collection-desk')
  if(r.page==='trade'&&r.view==='wms')return canViewLogistics(session)
  if(r.page==='desk')return ['sales-desk','collection-desk','ad-monitor'].includes(r.work?.name)&&!!session.desk_access?.includes('/api/'+r.work.name)
  if(['sales_follow','my_clients','my_quotes','repurchase'].includes(r.page))return session.role==='sales'&&(session.full_suite||session.localContext==='acceptance')&&hasModule(session,r.page)&&!!session.desk_access?.includes('/api/sales-desk')
  if(['my_products','crosscheck'].includes(r.page))return (session.full_suite||session.localContext==='acceptance')&&['admin','sales'].includes(session.role)&&hasModule(session,r.page)&&session.desk_access?.includes('/api/sales-desk')
  if(r.page==='archive'&&session.role==='sales')return session.localContext==='acceptance'&&session.localArchive==='private'&&hasModule(session,'materials')
  if(r.page==='archive')return session.role==='admin' && !session.ad_scoped &&
    ['sample','reports','acceptance'].includes(session.localContext)&&['private','trial'].includes(session.localArchive)
  if(r.page==='staff')return session.role==='admin'
  if(r.page==='helper'&&session.role==='sales'&&session.realAgent&&(session.full_suite||session.localContext==='acceptance'))return hasModule(session,'sales')
  if(r.page==='helper'||r.page==='model')return hasModule(session,'assistant')
  if(r.page==='feishu')return hasModule(session,'feishu')
  // An employee opening the admin link can switch account, but cannot run setup.
  if(r.page==='settings'||r.page==='feishu-setup')return true
  if(r.page==='contracts')return !!session.can_manage_contracts&&hasModule(session,'ads')
  if(r.page==='products')return hasModule(session,'trade')&&!!session.desk_access?.includes('/api/sales-desk')
  if(r.page==='names')return !!(hasModule(session,'sales')&&canUseFinance(session)&&!restrictedPreview(session)&&
    session.desk_access?.includes('/api/sales-desk')&&session.desk_writes?.includes('/api/sales-desk'))
  if(r.desk)return !!session.desk_access?.includes('/api/'+r.desk)
  if(r.pick||r.page==='ads')return !!session.agent_feed&&hasModule(session,'ads')
  if(r.page==='trade'&&['pricing','alignment','maintenance','performance'].includes(r.view))
    return !!(hasModule(session,'sales')&&session.desk_writes?.includes('/api/sales-desk')&&
      (r.view==='performance'||(canUseFinance(session)&&!restrictedPreview(session))))
  if(r.page==='trade'&&r.view==='orders')return hasModule(session,'sales')&&
    !!(session.agent_feed||session.desk_access?.includes('/api/sales-desk'))
  return r.page==='home'||(['trade','finance'].includes(r.page)&&hasModule(session,r.page))
}

export function canUseFinance(session){
  return hasModule(session,'finance') && (['admin','finance'].includes(session.role) ||
    (session.localContext==='sample' && session.role==='editor'))
}
