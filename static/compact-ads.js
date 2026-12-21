(() => {
  'use strict'
  const el = id => document.getElementById(id)
  const day = el('day'), search = el('search'), status = el('status')
  const logout = el('logout'), refresh = el('refresh'), home = el('home')
  const table = document.querySelector('table'), tbody = table.querySelector('tbody')
  const money = new Intl.NumberFormat('zh-CN', {style:'currency', currency:'CNY'})
  const amount = n => Number.isSafeInteger(n) ? money.format(n / 100) : '未上报'
  let token = '', rows = [], version = 0, leaving = false

  function clear(){
    rows = []
    table.hidden = true
    tbody.replaceChildren()
    search.disabled = true
  }
  function expired(){
    ++version
    clear()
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
    status.textContent = !rows.length ? '当日暂无已分配的账户，请向管理员核对授权范围与账户起始日期。' :
      !matches.length ? '没有匹配的账户，请调整搜索条件。' :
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
  async function load(){
    if(leaving||document.hidden)return
    const run = ++version, selected = day.value
    clear()
    refresh.disabled = true
    status.textContent = '正在读取授权范围内的广告账本…'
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
      day.value = data.day
      rows = data.rows
      search.disabled = !rows.length
      render()
    }catch(e){
      if(run!==version)return
      if(e.status===401||e.status===403)return expired()
      clear()
      status.textContent = '暂时无法读取，请重新读取或刷新页面。'
      if(!token)home.hidden = false
    }finally{if(run===version)refresh.disabled = false}
  }
  el('filters').addEventListener('submit',e=>{e.preventDefault();load()})
  day.addEventListener('change',()=>{
    if(day.validity.valid)return load()
    ++version
    clear()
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
    else if(home.hidden)load()
  })
  window.addEventListener('pagehide',()=>{++version;clear()})
  window.addEventListener('pageshow',e=>{if(e.persisted)location.reload()})
  setInterval(()=>{if(token&&!document.hidden&&!leaving&&!refresh.disabled&&day.validity.valid)load()},60000)
  load()
})()
