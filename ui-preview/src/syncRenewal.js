// All timestamps in proposals are in Asia/Shanghai. Keep collector-specific precision.
export function renewalDraft(plan,chosen,day,now=Date.now()){
 const issue=error=>({error})
 if(!chosen.length)return issue('请选择至少一项采集任务。')
 if(new Set(chosen).size!==chosen.length)return issue('同一任务只能选择一次。')
 if(!/^\d{4}-\d{2}-\d{2}$/.test(day)||!Number.isFinite(Date.parse(day))||
    new Date(day).toISOString().slice(0,10)!==day)return issue('请填写有效的续采截止日期。')
 const until=day+' 23:59:59'
 if(until<=plan.checked_at||Date.parse(day+'T23:59:59+08:00')<=now)return issue('新截止时间须晚于当前北京时间。')
 const items=[]
 for(const channel of chosen){
  const row=plan.channels.find(r=>r.channel===channel)
  if(!row)return issue('采集任务已变化，请刷新。')
  const previous=row.deadline.until||null
  if(row.deadline.state==='invalid')return issue(row.name+'的原截止时间无效，请先修正原配置。')
  if(previous && previous>=until)return issue(row.name+'的新期限须晚于原计划。')
  const task_until=channel==='retail'?day:until
  items.push({channel,previous,task_until,web_until:task_until})
 }
 return {doc:{version:1,checked_at:plan.checked_at,items}}
}

export function saveRenewal(doc){
 const link=document.createElement('a')
 const url=URL.createObjectURL(new Blob([JSON.stringify(doc,null,2)],{type:'application/json;charset=utf-8'}))
 link.href=url
 link.download='吉客云续采预检_'+doc.checked_at.slice(0,10)+'.json'
 document.body.append(link)
 link.click()
 link.remove()
 setTimeout(()=>URL.revokeObjectURL(url),5000)
}
