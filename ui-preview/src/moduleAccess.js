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
  if(r.desk)return !!session.desk_access?.includes('/api/'+r.desk)
  if(r.pick||r.page==='ads')return !!session.agent_feed&&hasModule(session,'ads')
  if(r.page==='trade'&&r.view==='orders')return hasModule(session,'sales')&&
    !!(session.agent_feed||session.desk_access?.includes('/api/sales-desk'))
  return r.page==='home'||(['trade','finance'].includes(r.page)&&hasModule(session,r.page))
}

export function canUseFinance(session){
  return hasModule(session,'finance') && (['admin','finance'].includes(session.role) ||
    (session.localContext==='sample' && session.role==='editor'))
}
