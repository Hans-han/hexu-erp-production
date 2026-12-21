import React,{useState} from 'react'
import {Button} from './ui.jsx'
import {renewalDraft,saveRenewal} from './syncRenewal.js'
import './syncRenewal.css'

function Task({row,selected,toggle}){
 const finance=row.channel==='supplier'
 return <div className="renewal-item">
   <label><input type="checkbox" checked={selected} onChange={toggle}/><b>{row.name}</b>
    <span className={row.deadline.state==='scheduled'?'':'renewal-warn'}>{row.deadline.label}</span></label>
   <div>{row.state}{row.issue&&' · '+row.issue}</div>
   <div>{finance?'已读财务资料的基准时间':'上次成功'}　{row.last_success_at||'暂无成功时间'}</div>
   {row.as_of&&row.as_of!==row.last_success_at&&<div>已发布数据截至　{row.as_of}</div>}
   {row.attempted_at&&<div>本轮尝试　{row.attempted_at}</div>}
   {row.resume_at&&<div>保存进度　{row.resume_at}，当前仍展示上次完整窗口。</div>}
   {row.categories?.map(c=><div key={c.name}>{c.name} · {c.state} · {c.last_success_at||'暂无成功时间'}</div>)}
   <small>{row.tip}</small>
 </div>
}

export default function SyncRenewal({plan,retry}){
 const [selected,pick]=useState([]),[day,change]=useState(''),[failure,fail]=useState('')
 const draft=renewalDraft(plan,selected,day)
 function toggle(key){
  fail('')
  pick(keys=>keys.includes(key)?keys.filter(k=>k!==key):[...keys,key])
 }
 function save(){
  const fresh=renewalDraft(plan,selected,day)
  if(fresh.error)return fail(fresh.error)
  try{saveRenewal(fresh.doc)}catch{fail('下载失败，请重试。')}
 }
 return <details className="jky-renewal">
  <summary>吉客云续采预检</summary>
  <div className="between"><small>北京时间 {plan.checked_at}</small><Button kind="link" onClick={retry}>刷新计划</Button></div>
  <p>请选择需要延长的任务。采集截止日期与平台授权期限分别核对。未接入快照时，请先核实该任务是否启用。</p>
  {plan.channels.map(row=><Task key={row.channel} row={row} selected={selected.includes(row.channel)} toggle={()=>toggle(row.channel)}/>)}
  <label className="renewal-date">续采截止日期（北京时间，当天结束）
    <input type="date" value={day} min={plan.checked_at.slice(0,10)} onChange={e=>{change(e.target.value);fail('')}}/>
  </label>
  {draft.error?<p role="status">{draft.error}</p>:<div className="renewal-output">
   <strong>已核对 {draft.doc.items.length} 组参数</strong>
   {draft.doc.items.map(item=>{
    const row=plan.channels.find(r=>r.channel===item.channel)
    return <div key={item.channel}><b>{row.name}</b>
     <code>{row.module} --until "{item.task_until}"</code>
     <code>{row.key}="{item.web_until}"</code>
    </div>
   })}
  </div>}
  {failure&&<div role="alert">{failure}</div>}
  <Button kind="primary" onClick={save} disabled={!!draft.error}>下载续采预检清单</Button>
  <p>仅生成参数清单，尚未更新任务。请技术人员核对定时器日期、采集器参数与网页配置。执行续采后要刷新并复查上次成功时间。</p>
 </details>
}
