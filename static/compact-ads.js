(() => {
  'use strict'
  const el = id => document.getElementById(id)
  const day = el('day'), search = el('search'), status = el('status')
  const logout = el('logout'), refresh = el('refresh'), home = el('home')
  const table = document.querySelector('table'), tbody = table.querySelector('tbody')
  const money = new Intl.NumberFormat('zh-CN', {style:'currency', currency:'CNY'})
  const amount = n => Number.isSafeInteger(n) ? money.format(n / 100) : '未上报'
  let token = '', rows = [], reportState = '', version = 0, leaving = false

  const summary=el('ad-summary')
  function renderSummary(matches){
    summary.replaceChildren()
    summary.hidden=!matches.length
    if(summary.hidden)return
    const daily=matches.filter(r=>Number.isSafeInteger(r.daily_cents))
    const month=matches.filter(r=>Number.isSafeInteger(r.month_cents))
    const sum=(list,key)=>list.length?amount(list.reduce((n,r)=>n+r[key],0)):'未上报'
    for(const [label,value,note] of [
      ['当日已报消耗',sum(daily,'daily_cents'),daily.length+' / '+matches.length+' 户已报'],
      ['月内已报累计',sum(month,'month_cents'),month.length+' 户有记录'],
      ['当日有消耗',daily.filter(r=>r.daily_cents>0).length+' 户',matches.length-daily.length+' 户未上报']
    ]){
      const card=document.createElement('div')
      const total=document.createElement('strong'),caption=document.createElement('small')
      total.textContent=value
      caption.textContent=note
      card.append(label,total,caption)
      summary.append(card)
    }
  }
  function clear(){
    renderSummary([])
    rows = []
    table.hidden = true
    tbody.replaceChildren()
    search.disabled = true
  }
  function expired(){
    ++version
    clear()
    refresh.hidden = true
    token = ''
    el('name').textContent = search.value = ''
    logout.disabled = refresh.disabled = day.disabled = true
    status.textContent = '登录已过期或权限已变化，请重新登录。'
    home.hidden = false
  }
  function cell(tr, text, label){
    const td = document.createElement('td')
    td.textContent = text
    if(label)td.dataset.label = label
    tr.append(td)
    return td
  }
  function render(){
    const term = search.value.trim().toLowerCase()
    const matches = rows.filter(r => [r.client,r.account_id].some(v => String(v).toLowerCase().includes(term)))
    tbody.replaceChildren()
    renderSummary(matches)
    for(const row of matches){
      const tr = document.createElement('tr')
      const td = cell(tr,row.client)
      const info = document.createElement('small')
      info.textContent = [row.account_id,row.product].filter(Boolean).join(' · ')
      td.append(info)
      cell(tr,amount(row.daily_cents),'当日消耗')
      cell(tr,amount(row.month_cents),'月内累计')
      cell(tr,'已报 '+row.reported_days+' 天'+(row.missing_days?' · 缺 '+row.missing_days+' 天':''),'月内上报')
      tbody.append(tr)
    }
    table.hidden = !matches.length
    const emptyMessages = {
      scope_changed:'账户归属或快照有变化，已隐藏待核数据，请联系管理员。',
      open_day:'当日尚未结束，请选择更早的日期。',
      source_error:'千川快照读取失败，未显示数据。请重试或联系管理员。',
      no_source:'本机尚无千川日报快照，请联系管理员检查采集。',
    }
    const empty=emptyMessages[reportState]
    status.textContent = !rows.length ? empty || '当日暂无已分配的账户，请向管理员核对授权范围与账户起始日期。' :
      !matches.length ? '没有匹配的账户，请调整搜索条件。' :
      (reportState==='scope_changed'?empty+' ':'')+
      (reportState==='unreported'?'所选日期暂未上报当日消耗 · ':'')+
      '显示 '+matches.length+' / '+rows.length+' 个账户 · 未上报的日期不记作零消耗'
  }
  async function request(path, exit=false){
    const ctl = new AbortController()
    const timeout = setTimeout(()=>ctl.abort(),15000)
    try{
      const response = await fetch(path,{
        method:exit?'POST':'GET',body:exit?'{}':undefined,
        mode:'same-origin',credentials:'same-origin',redirect:'error',cache:'no-store',signal:ctl.signal,
        headers:{Accept:'application/json',...(token?{'X-CSRF-Token':token}:{}),
          ...(exit?{'Content-Type':'application/json'}:{})}
      })
      if(!response.ok)throw Object.assign(new Error(),{status:response.status})
      return await response.json()
    }finally{ clearTimeout(timeout) }
  }
  async function load(background=false){
    if(leaving||document.hidden||(!home.hidden&&refresh.hidden))return
    const run = ++version, selected = day.value
    if(!background){
      clear()
      status.textContent = '正在读取授权范围内的广告账本…'
    }
    refresh.disabled = true
    refresh.hidden = true
    try{
      if(!token){
        const session = await request('/api/session')
        if(run!==version)return
        if(session.authenticated!==true||session.ad_scoped!==true||session.demo!==false||!session.csrf)return expired()
        token = session.csrf
        el('name').textContent = session.username
        day.max = session.today
        day.disabled = logout.disabled = false
      }
      const data = await request('/api/my-ads'+(selected?'?day='+encodeURIComponent(selected):''))
      if(run!==version)return
      if(!Array.isArray(data.rows)||!data.day||(selected&&data.day!==selected))throw new Error()
      home.hidden = true
      day.value = data.day
      el('data-source').textContent = (data.source ? data.source+' · ' : '广告账本 · ')+'只显示已授权账户，月内累计仅计已报日期。'
      rows = data.rows
      reportState = data.report_state || ''
      refresh.hidden = reportState !== 'source_error'
      search.disabled = !rows.length
      render()
    }catch(e){
      if(run!==version)return
      if(e.status===401||e.status===403)return expired()
      clear()
      refresh.hidden = false
      status.textContent = '暂时无法确认访问权限，已隐藏上次数据。可重试，系统也会自动检查。'
      if(!token)home.hidden = false
    }finally{if(run===version)refresh.disabled = false}
  }
  el('filters').addEventListener('submit',e=>{e.preventDefault();if(!refresh.hidden&&!refresh.disabled)load()})
  day.addEventListener('change',()=>{
    if(day.validity.valid)return load()
    ++version
    clear()
    refresh.hidden = true
    refresh.disabled = false
    status.textContent = '请选择有效的业务日期。'
  })
  search.addEventListener('input',render)
  logout.addEventListener('click',async()=>{
    if(!token||leaving)return
    ++version
    leaving = true
    clear()
    logout.disabled = refresh.disabled = day.disabled = true
    status.textContent = '正在退出…'
    try{
      await request('/api/logout',true)
      location.replace('/')
      location.reload()
    }catch(e){
      if(e.status===401||e.status===403)return expired()
      logout.disabled = false
      leaving = false
      status.textContent = '未能确认退出，请重试。'
    }
  })
  document.addEventListener('visibilitychange',()=>{
    if(document.hidden){++version;clear()}
    else if(home.hidden&&day.validity.valid)load()
  })
  window.addEventListener('pagehide',()=>{++version;clear()})
  window.addEventListener('pageshow',e=>{if(e.persisted)location.reload()})
  setInterval(()=>{if(!document.hidden&&!leaving&&!refresh.disabled&&day.validity.valid)load(true)},60000)
  load()
})()
