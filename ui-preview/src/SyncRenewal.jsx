import React,{useState} from 'react'
import {Button} from './ui.jsx'
import {renewalDraft,saveRenewal} from './syncRenewal.js'
import './syncRenewal.css'

function Task({row,selected,toggle}){
 const finance=row.channel==='supplier'
 const failed=row.categories?.filter(c=>c.state==='失败').map(c=>c.name)||[]
 return <div className="renewal-item">
   <label><input type="checkbox" checked={selected} onChange={toggle}/><b>{row.name}</b>
    <span className={row.deadline.state==='scheduled'?'':'renewal-warn'}>{row.deadline.label}</span></label>
   <div>{row.state}{row.issue&&' · '+row.issue}</div>
   {failed.length>0&&<div className="renewal-warn">{failed.join('、')}未更新。{failed.some(name=>name.includes('余额'))&&'缺失余额不能按零处理。'}续采只延长计划，仍需核对接口返回。</div>}
   <div>{finance?'已读财务资料的基准时间':'上次成功'}　{row.last_success_at||'暂无成功时间'}</div>
   {row.resume_at&&<div>保存进度　{row.resume_at}，当前仍展示上次完整窗口。</div>}
   <details open={failed.length>0||undefined}>
    <summary>{finance?'查看各类资料与采集时间':'查看采集详情'}</summary>
    {row.as_of&&row.as_of!==row.last_success_at&&<div>已发布数据截至　{row.as_of}</div>}
    {row.attempted_at&&<div>本轮尝试　{row.attempted_at}</div>}
    {row.categories?.map(c=><div key={c.name} className={c.state==='失败'?'renewal-warn':''}>{c.name} · {c.state} · {c.last_success_at||'暂无成功时间'}</div>)}
    <small>{row.tip}</small>
   </details>
 </div>
}

export default function SyncRenewal({plan}){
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
  <small>上次检查 {plan.checked_at}（北京时间）</small>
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
  <p>下载清单不会修改任务。请技术人员核对定时器日期、采集器参数与网页配置。续采后请核对上次成功时间。</p>
 </details>
}
