(() => {
  'use strict'
  const el = id => document.getElementById(id)
  const day = el('day'), search = el('search'), status = el('status')
  const logout = el('logout'), refresh = el('refresh'), home = el('home')
  const table = document.querySelector('table'), tbody = table.querySelector('tbody')
  const money = new Intl.NumberFormat('zh-CN', {style:'currency', currency:'CNY'})
  const amount = n => Number.isSafeInteger(n) ? money.format(n / 100) : '未上报'
  let token = '', rows = [], reportState = '', version = 0, leaving = false
  const assistant=el('ad-assistant'), controls=assistant.querySelector('fieldset')
  const question=el('question'),answer=el('ad-answer')
  let activeOnly=false,topTen=false,showAnswer=false
  const reported=r=>Number.isSafeInteger(r.daily_cents)

  const summary=el('ad-summary')
  const heading=table.querySelector('thead tr')
  const dailyLabels=[...heading.children].map(th=>th.textContent)
  const previewLabels=['客户与账户','标准推广','全域直播','全域商品','盘中合计']
  let intraday=null
  function setHeading(labels){
    heading.replaceChildren(...labels.map(label=>{
      const th=document.createElement('th')
      th.textContent=label
      return th
    }))
  }
  function renderSummary(matches){
    summary.replaceChildren()
    summary.hidden=!matches.length
    if(summary.hidden)return
    const daily=matches.filter(r=>Number.isSafeInteger(r.daily_cents))
    const month=matches.filter(r=>Number.isSafeInteger(r.month_cents))
    const sum=(list,key)=>list.length?amount(list.reduce((n,r)=>n+r[key],0)):'未上报'
    cards([
      ['当日已报消耗',sum(daily,'daily_cents'),daily.length+' / '+matches.length+' 户已报'],
      ['月内已报累计',sum(month,'month_cents'),month.length+' 户有记录'],
      ['当日有消耗',daily.filter(r=>r.daily_cents>0).length+' 户',matches.length-daily.length+' 户未上报']
    ])
  }
  function cards(items){
    for(const [label,value,note] of items){
      const card=document.createElement('div')
      const total=document.createElement('strong'),caption=document.createElement('small')
      total.textContent=value
      caption.textContent=note
      card.append(label,total,caption)
      summary.append(card)
    }
  }
  function clear(){
    intraday=null
    el('data-source').textContent=''
    renderSummary([])
    controls.disabled=true
    answer.textContent=question.value=''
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
  function renderPreview(term){
    const fields=['standard_cents','live_cents','goods_cents','total_cents']
    let matches=intraday.rows.filter(r=>[r.client,r.account_id].some(v=>v.toLowerCase().includes(term)))
    if(activeOnly)matches=matches.filter(r=>r.total_cents>0)
    if(topTen)matches=matches.sort((a,b)=>b.total_cents-a.total_cents).slice(0,10)
    const sum=key=>matches.reduce((n,r)=>n+r[key],0)
    const total=amount(sum('total_cents'))
    const time=intraday.observed_to.slice(11,19)
    tbody.replaceChildren()
    summary.replaceChildren()
    summary.hidden=table.hidden=!matches.length
    if(matches.length)cards([
      ['今日盘中参考',total,'截至 '+time+'（北京） · 尚未日结'],
      ['标准推广',amount(sum('standard_cents')),matches.length+' 户'],
      ['全域推广',amount(sum('live_cents')+sum('goods_cents')),'直播 + 商品']
    ])
    for(const row of matches){
      const tr=document.createElement('tr')
      const info=document.createElement('small')
      info.textContent=row.account_id
      cell(tr,row.client).append(info)
      fields.forEach((key,i)=>cell(tr,amount(row[key]),previewLabels[i+1]))
      tbody.append(tr)
    }
    status.textContent=matches.length?'显示 '+matches.length+' / '+intraday.rows.length+' 个账户 · 盘中合计为标准推广、全域直播和全域商品之和':'没有匹配的账户，请调整筛选。'
    answer.textContent=showAnswer&&matches.length?'截至 '+time+'，筛选范围内 '+matches.length+' 户盘中合计 '+total+'，尚未日结。':''
  }
  function render(){
    const term = search.value.trim().toLowerCase()
    if(intraday)return renderPreview(term)
    let matches = rows.filter(r => [r.client,r.account_id].some(v => String(v).toLowerCase().includes(term)))
    const absent=matches.filter(r=>!reported(r)).length
    if(activeOnly)matches=matches.filter(r=>reported(r)&&r.daily_cents>0)
    if(topTen)matches=matches.filter(reported).sort((a,b)=>b.daily_cents-a.daily_cents).slice(0,10)
    tbody.replaceChildren()
    renderSummary(matches)
    if(showAnswer){
      const known=matches.filter(reported)
      const total=known.reduce((n,r)=>n+r.daily_cents,0)
      const filters=[day.value,term&&'当前搜索范围',activeOnly&&'仅有消耗',topTen&&'当日消耗前十'].filter(Boolean)
      const result=known.length?known.length+' 户已报合计 '+amount(total):'没有符合条件的已报消耗'
      answer.textContent=filters.join(' · ')+'，'+result+(absent?'。另有 '+absent+' 户未上报，未计入':'')
    }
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
  // The assistant can only change the existing filters. Free text never
  // leaves this page, and the server still authorizes each requested day.
  function ask(value,toggle=false){
    if(!token||leaving||controls.disabled||document.hidden)return
    const text=value.normalize('NFKC').replace(/[\s，,。？?!！]/g,'')
      .replace(/^(?:请)?(?:帮我|给我)?(?:看一下|看看|展示|显示)?/,'')
    const reset=/^(?:清空筛选|重置筛选|全部账户|显示全部|全部)$/.test(text)
    const summaryOnly=/^(?:查看|看|显示)?(?:汇总|消耗汇总|总消耗)$/.test(text)
    const yesterday=/^昨[日天]/.test(text)
    const today=/^今[日天]/.test(text)
    const rest=text.replace(/^[昨今][日天]/,'')
    const positive=/^(?:只看|仅看|筛选)?有消耗(?:的)?(?:账户|账号)?(?:前十|前10)?$/.test(rest)
    const top=/(?:前十|前10)(?:名|个账户|个账号)?$/.test(rest)
    if(!reset&&!summaryOnly&&!positive&&
       !/^(?:查看|看)?(?:当日|广告|账户)?(?:消耗|日耗|消费)?(?:排名|排行)?(?:前十|前10)(?:名|个账户|个账号)?$/.test(rest)&&
       !((today||yesterday)&&/^(?:广告|账户)?(?:消耗|日耗|消费|汇总|消耗汇总)?$/.test(rest))){
      answer.textContent='仅支持本页广告查询。试试「昨日消耗」「只看有消耗」或「前十」。'
      return
    }
    if(reset){activeOnly=topTen=false;search.value=''}
    if(positive)activeOnly=toggle?!activeOnly:true
    if(top)topTen=toggle?!topTen:true
    for(const button of assistant.querySelectorAll('[aria-pressed]')){
      button.setAttribute('aria-pressed',String(button.textContent==='前十'?topTen:activeOnly))
    }
    question.value=''
    showAnswer=true
    if(today||yesterday){
      const stamp=Date.parse(day.max+'T00:00:00Z')
      if(!Number.isFinite(stamp)){answer.textContent='无法核实业务日期，请重新登录。';return}
      const previous=new Date(stamp-(today?0:86400000)).toISOString().slice(0,10)
      if(day.value!==previous){day.value=previous;return load()}
    }
    render()
  }
  assistant.addEventListener('submit',e=>{e.preventDefault();ask(question.value)})
  for(const button of assistant.querySelectorAll('[data-ask]')){
    button.addEventListener('click',()=>ask(button.textContent,true))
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
      const preview=data.intraday
      intraday=reportState==='open_day'&&data.day===day.max&&!rows.length&&
        preview?.observed_to?.startsWith(data.day+'T')&&Array.isArray(preview.rows)&&preview.rows.length&&
        preview.rows.every(r=>[r.standard_cents,r.live_cents,r.goods_cents,r.total_cents].every(n=>Number.isSafeInteger(n)&&n>=0)&&
          r.total_cents===r.standard_cents+r.live_cents+r.goods_cents)?preview:null
      el('today-preview').hidden=data.source!=='本机千川账户快照'
      if(intraday)el('data-source').textContent='今日盘中参考 · 截至 '+intraday.observed_to.slice(11,19)+'（北京） · 尚未日结，不计入月累计。'
      setHeading(intraday?previewLabels:dailyLabels)
      controls.disabled=false
      refresh.hidden = reportState !== 'source_error'
      search.disabled = !rows.length&&!intraday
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
