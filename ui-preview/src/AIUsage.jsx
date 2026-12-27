import React,{useState} from 'react'
import {Button} from './ui.jsx'
import {post,useRead} from './liveApi.js'

const format=n=>Number(n).toLocaleString('zh-CN')
const labels={analysis:'表格分析',wechat:'微信收单',names:'品名校对',assistant:'模型查数',report:'助手报表',harness:'Harness 查询'}

function Budget({member,refresh,onEditing}){
  const [text,setText]=useState(String(member.budget??''))
  const [error,fail]=useState(''),[busy,wait]=useState(false)
  async function change(){
    const value=text.trim()
    if(value&&!/^(0|[1-9]\d{0,8}|1000000000)$/.test(value))return fail('请输入 0 至 10 亿的整数，留空表示不限。')
    fail('');wait(true)
    try{
      await post('/api/assistant',{action:'set_ai_budget',user_id:member.user_id,revision:member.revision,
        budget:value===''?null:Number(value)})
      refresh('已更新 '+member.name+' 的周额度。')
    }catch(e){fail(e.message)}finally{wait(false)}
  }
  return <div className="stack">
    <label>每周额度（Token）
      <input type="text" inputMode="numeric" maxLength={10} placeholder="不限" value={text}
        onChange={e=>{setText(e.target.value);onEditing?.(e.target.value!==String(member.budget??''))}} disabled={busy}/>
    </label>
    <small>留空不限，填 0 暂停云端调用。达到额度后暂停下一次请求，单次调用可能超出余额。</small>
    <div><Button onClick={change} disabled={busy||text.trim()===String(member.budget??'')}>{busy?'保存中…':'保存周额度'}</Button></div>
    {error&&<p className="ea-alert" role="alert">{error.includes('额度版本已变化')?
      <>额度已被修改。<Button kind="link" disabled={busy} onClick={()=>refresh('请核对 '+member.name+' 的最新周额度。')}>放弃修改，查看最新额度</Button></>:error}</p>}
  </div>
}

export function UsagePanel({report,refresh,onEditing,id=report.me,choose}){
  const member=report.members.find(r=>r.user_id===id)||report.members.find(r=>r.user_id===report.me)
  if(!member)return null
  return <>
    {report.admin&&<label>查看员工用量<select value={member.user_id} onChange={e=>{onEditing?.(false);choose(Number(e.target.value))}}>
      {report.members.map(u=><option key={u.user_id} value={u.user_id}>{u.name} · {format(u.total)} Token</option>)}
    </select></label>}
    <div className="between"><strong>{format(member.total)} Token 已记录</strong>
      <span>{member.remaining==null?'未设周额度':'剩余 '+format(member.remaining)}</span></div>
    <small>输入 {format(member.inputs)} · 输出 {format(member.outputs)} · 共 {member.calls} 次请求</small>
    {report.model&&<div style={{padding:'14px 16px',borderRadius:12,background:'var(--soft,#f0f5f2)'}} className="stack">
      <div className="between"><strong>DeepSeek · 对话与报表</strong><span>{format(member.deepseek_tokens)} Token</span></div>
      <div className="between"><span>本周可估费用</span><strong>{member.estimate!=null?
        '¥'+Number(member.estimate).toLocaleString('zh-CN',{minimumFractionDigits:2,maximumFractionDigits:12}):
        report.prices.output==null?'费率未设置':'暂无可估费用'}</strong></div>
      <small>{member.deepseek_calls} 次请求，{member.priced} 次已估价。仅作参考，实际扣费以服务方账单为准。</small>
      {!!member.unpriced&&<small>{member.unpriced} 次未计费率或缺少缓存明细，未计入估算。</small>}
    </div>}
    {member.budget>0&&<progress aria-label="本周额度使用进度" max={member.budget}
      value={Math.min(member.total,member.budget)} style={{width:'100%'}}/>}
    {member.details.map(d=><div key={d.provider+d.purpose} className="between">
      <span>{labels[d.purpose]} · {d.provider}</span><span>{d.calls} 次 · {format(d.total)} Token</span>
    </div>)}
    {(member.unknown>0||member.pending>0)&&<p className="ea-alert">{member.pending} 次处理中，{member.unknown} 次无有效用量回执。未确认的用量不计入合计，请向服务商核实。</p>}
    <small>{report.week} 起算，下次重置为北京时间 {report.renew} 00:00。仅统计本系统接入后服务商返回的用量，输入已含缓存。</small>
    {report.admin&&<Budget key={member.user_id+'-'+member.revision} member={member} refresh={refresh} onEditing={onEditing}/>}
  </>
}

export default function AIUsage(){
  const [id,choose]=useState()
  const [editing,setEditing]=useState(false)
  const {data,error,loading,retry,stale}=useRead('/api/assistant?view=usage',{auto:true,paused:editing})
  const [notice,tell]=useState('')
  return <section className="ea-block stack" aria-label="模型用量">
    <h3>本周 AI 用量</h3>
    {stale&&<small role="status">用量暂未更新，显示上次记录。</small>}
    {notice&&<span role="status">{notice}</span>}
    {loading?<small>正在核对用量…</small>:error||!data?.members?<small role="alert">用量暂不可用。<Button kind="link" onClick={retry}>重试</Button></small>:
      <UsagePanel report={data} id={id} choose={choose} onEditing={setEditing} refresh={message=>{setEditing(false);tell(message);retry()}}/>}
  </section>
}
