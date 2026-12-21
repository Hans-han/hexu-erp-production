import React, {useEffect, useMemo, useRef, useState} from 'react'
import {dailyTimes,validSchedule,sameSchedule,saveSchedule,setupReason} from './feishuSchedule.js'
import qrCode from 'qrcode-generator'
import {ReportReceipts} from './FeishuReports.jsx'
import {api, post, useRead} from './liveApi.js'
import {Button, Tag} from './ui.jsx'

const endpoint='/api/employee/feishu'
const pending=['waiting','scanning','confirm']
const reportPath='/api/report-delivery'

// The single-use ticket never goes to an external image host, URL bar or browser storage.
function BindingCode({url}) {
  const path=useMemo(()=>{
    if(!url || !window.isSecureContext || !url.startsWith(location.origin+'/'))return null
    const suffix=url.slice(location.origin.length)
    if(!/^\/auth\/employee\/feishu\/start\?ticket=[A-Za-z0-9_-]{43}$/.test(suffix))return null
    const qr=qrCode(0,'M')
    qr.addData(url)
    qr.make()
    const n=qr.getModuleCount()
    let d=''
    for(let y=0;y<n;y++)for(let x=0;x<n;x++)if(qr.isDark(y,x))d+='M'+x+' '+y+'h1v1h-1z'
    return {d,size:n+8}
  },[url])
  if(!path)return <p className="ea-alert">二维码已失效，请取消后重新生成。</p>
  return <svg className="ea-qr" viewBox={'-4 -4 '+path.size+' '+path.size} shapeRendering="crispEdges"
      role="img" aria-label="飞书个人绑定二维码"><path d={path.d}/></svg>
}

export function useFeishu(active,allowed=true) {
  const [info,setInfo]=useState(null),[error,setError]=useState(''),[busy,setBusy]=useState('')
  const [deadline,setDeadline]=useState(0)
  const latest=useRef(null)
  async function refresh(action,extra={}) {
    latest.current?.abort()
    const controller=new AbortController()
    latest.current=controller
    const {signal}=controller
    if(action)setBusy(action)
    setError('')
    try{
      const value=action?await post(endpoint,{action,...extra},{signal}):await api(endpoint,{signal})
      if(signal.aborted)return
      // The server issues the URL only on start. Never restore it after a different challenge.
      setInfo(old=>({...value,url:action==='start'?value.url:
        value.stage==='waiting'&&old?.expires_at===value.expires_at?old?.url:null}))
      setDeadline(value.expires_in!=null?Date.now()+Math.max(0,value.expires_in)*1000:
        Number(value.expires_at||0)*1000)
    }catch(e){
      if(!signal.aborted)setError(e.message)
    }finally{
      if(!signal.aborted)setBusy('')
    }
  }
  useEffect(()=>{
    if(allowed)refresh()
    return ()=>latest.current?.abort()
  },[allowed])
  useEffect(()=>{
    if(active && !busy && !error && ['waiting','scanning'].includes(info?.stage)){
      const timer=setTimeout(()=>refresh(),2200)
      return ()=>clearTimeout(timer)
    }
  },[info,busy,error,active])
  return {info,busy,error,refresh,deadline,allowed}
}

export function FeishuSettings({link,username,done,session}) {
  const {info,busy,error,refresh,deadline}=link
  const [unbind,setUnbind]=useState(false),[code,setCode]=useState('')
  const [now,setNow]=useState(Date.now)
  const stage=info?.stage, left=Math.max(0,Math.ceil((deadline-now)/1000))
  const inProgress=pending.includes(stage)
  const canSubscribe=session?.desk_access?.includes(reportPath)&&session?.desk_writes?.includes(reportPath)
  const reason=info&&setupReason(info,canSubscribe)
  const reports=!error&&info?.eligible&&canSubscribe
  useEffect(()=>{
    if(inProgress){
      const timer=setInterval(()=>setNow(Date.now()),1000)
      return ()=>clearInterval(timer)
    }
  },[inProgress])
  function perform(action) {
    const args=action==='confirm'?{confirmation:info.confirmation,match_code:code}:{}
    setCode('')
    setUnbind(false)
    refresh(action,args)
  }
  const expired=inProgress&&deadline>0&&left===0
  const lost=stage==='waiting'&&!info?.url
  const step=info?.bound?2:stage==='confirm'?1:0
  return <div className="stack ea-settings">
    <div className="between"><h3>{username} 的飞书账号</h3>
      {info&&<Tag tone={info.bound?'green':'gray'}>{info.bound?'已绑定':'未绑定'}</Tag>}</div>
    {info?.eligible&&<ol className="ea-steps" aria-label="飞书日报设置步骤">
      {['飞书扫码','核对身份','选择报表'].map((label,i)=>
        <li key={label} aria-current={step===i?'step':undefined}><b>{step>i?'✓':i+1}</b>{label}</li>)}
    </ol>}
    <p>广告消耗仅发到你和飞书应用机器人的私聊，不发到群聊。每次发送前都会核对你的 ERP 权限。</p>
    {error&&<div role="alert" className="ea-alert">{error} <Button kind="link" disabled={!!busy} onClick={()=>refresh()}>刷新绑定状态</Button></div>}
    {!info&&!error&&<p role="status">读取绑定状态…</p>}
    {info?.message&&info.eligible&&info.enabled&&!inProgress&&<p role="status">{info.message}</p>}
    {reports&&!info.bound&&!inProgress&&<p className="ea-status">企业启用定时推送后，扫码绑定即可在这里订阅千川昨日消耗、周报和月报。默认关闭，需本人勾选并保存。</p>}
    {info&&(
      info.bound?<div className="ea-block stack">
        <strong>飞书 · {info.name}</strong>
        {!unbind&&!busy&&!reason&&reports&&<ReportDelivery refresh={refresh}/>}
        {reason&&<><p className="ea-alert">{reason}</p>
          <div><Button kind="link" disabled={!!busy} onClick={()=>refresh()}>重新检查</Button></div></>}
        {unbind?<><p>解除后将取消个人订阅并停止发送新消息，飞书中的历史消息仍会保留。</p>
          <div className="row"><Button disabled={!!busy} onClick={()=>setUnbind(false)}>取消</Button>
            <Button disabled={!!busy} onClick={()=>perform('unbind')}>确认解除</Button></div></>:
          <div className="row"><Button kind="primary" onClick={done}>{session?.modules&&!session.modules.includes('assistant')?'完成':'返回查数'}</Button>
            <Button disabled={!!busy} onClick={()=>setUnbind(true)}>解除绑定</Button></div>}
      </div>:!info.eligible?<p className="ea-alert">{reason}</p>:
      !info.enabled?<div className="ea-block"><h3>需管理员完成企业接入</h3><p>{reason}</p>
        <ol><li>在企业自建应用中启用机器人。</li><li>配置登录回调与应用发消息权限，发布给使用员工。</li><li>接通 ERP 后，在此处使用飞书扫码。</li></ol>
        {session?.role==='admin'&&!session.localContext&&<a href="/#feishu-setup">进入飞书企业接入</a>}
        <Button disabled={!!busy} onClick={()=>refresh()}>重新检查</Button>
      </div>:inProgress?<div className="ea-block stack">
        {expired||lost?<><p>{expired?'绑定请求已过期。':'当前窗口未保留上次二维码。'}</p>
          <Button kind="primary" disabled={!!busy} onClick={()=>perform('start')}>重新生成二维码</Button></>:<>
          {stage==='waiting'&&<><strong>在手机飞书里打开「扫一扫」，扫描下方二维码。</strong>
            <BindingCode url={info.url}/><p>在手机上同意授权后，回到此页填写核对码。请保留此窗口，不要转发二维码。</p></>}
          {stage==='scanning'&&<p role="status">请在手机上完成授权，页面会自动更新。</p>}
          {stage==='confirm'&&<>
            <strong>确认将 {username} 绑定到飞书 · {info.name}</strong>
            <label>输入扫码手机上显示的 6 位核对码
              <input type="text" inputMode="numeric" autoComplete="off" maxLength={6} placeholder="六位数字"
                value={code} onChange={e=>setCode(e.target.value.replace(/\D/g,''))}/></label>
            <Button kind="primary" disabled={!!busy||!info.confirmation||code.length!==6} onClick={()=>perform('confirm')}>确认绑定</Button>
          </>}
          <div className="between">{deadline>0&&<small>剩余 {left} 秒</small>}
            {stage!=='confirm'&&<Button kind="link" onClick={()=>refresh()} disabled={!!busy}>已授权，检查进度</Button>}</div>
        </>}
        <Button disabled={!!busy} onClick={()=>perform('cancel')}>{expired?'关闭过期请求':'取消绑定'}</Button>
      </div>:<>
        {reason&&<p className="ea-alert">{reason}</p>}
        <Button kind="primary" disabled={!!busy} onClick={()=>perform('start')}>{busy==='start'?'正在生成二维码…':'扫码绑定飞书'}</Button>
      </>
    )}
  </div>
}

export function SendResult({state,check}) {
  if(!state)return null
  const labels={accepted:'飞书已受理，请在与机器人的私聊中查收。',sending:'正在等待飞书回执…',
    failed:'飞书发送失败，请核对个人绑定和应用权限。',unknown:'结果尚未确认，请先查看飞书私聊，避免重复发送。'}
  return <p className={['failed','unknown'].includes(state.status)?'ea-alert':'ea-status'} role="status">
    {state.message||labels[state.status]}
    {state.status==='unknown'&&<Button kind="link" onClick={()=>check(state.id)}>检查回执</Button>}
  </p>
}

export function useDelivery(){
  const [state,setState]=useState(null)
  const active=useRef(null)
  useEffect(()=>()=>active.current?.abort(),[])
  async function check(id,body,round=0){
    active.current?.abort()
    const controller=new AbortController()
    active.current=controller
    const {signal}=controller
    setState({id,status:'sending'})
    try{
      const data=body?await post(endpoint+'/send',{...body,request_id:id,confirm:true},{signal}):
        await api(endpoint+'/send?request_id='+encodeURIComponent(id),{signal})
      if(signal.aborted)return
      if(data.status==='sending'&&round<15){
        const timer=setTimeout(()=>check(id,null,round+1),2000)
        signal.addEventListener('abort',()=>clearTimeout(timer),{once:true})
      }else if(['accepted','failed','unknown'].includes(data.status)){
        setState({id,status:data.status,message:data.message})
      }else setState({id,status:'unknown'})
    }catch(e){
      if(signal.aborted)return
      if(body&&[400,403,404,409,422].includes(e.status))setState({id,status:'failed',message:e.message})
      else setState({id,status:'unknown'})
    }
  }
  return {state,check}
}

const reportOptions=[
  ['day','每天 09:30 起收昨日消耗'],
  ['week','周一 09:30 起收上周周报'],
  ['month','每月 1 日 09:30 起收上月月报']
]
function ReportDelivery({refresh}){
  const {data,error,retry}=useRead(reportPath)
  const [draft,setDraft]=useState(null)
  const [busy,wait]=useState(false)
  const [expected,verify]=useState(null)
  const [failure,fail]=useState('')
  function reload(){
    setDraft(null)
    verify(null)
    fail('')
    refresh()
    retry()
  }
  const conflict='飞书绑定或订阅已变化，请重新核对。'
  const mismatch=data&&expected&&!sameSchedule(data,expected)
  const issue=failure||(mismatch?conflict:error&&'暂时无法核实订阅状态。')
  if(issue)return <p className="ea-alert" role="alert">{issue} <Button kind="link" onClick={reload}>重新核对</Button></p>
  if(!data)return <p role="status">{expected?'正在核对订阅…':'读取订阅…'}</p>
  if(!validSchedule(data))
    return <p>千川日报、周报和月报的定时推送暂不可用。<Button kind="link" onClick={reload}>重新检查</Button></p>
  const current=draft||data
  const changed=current.low_balance!==data.low_balance||reportOptions.some(([key])=>current[key]!==data[key])||current.daily_time!==data.daily_time
  const update=patch=>{setDraft({...current,...patch});verify(null)}
  const subscribed=current.low_balance||reportOptions.some(([key])=>current[key])
  const receipts=data.receipts||(data.day&&data.daily_status?[{kind:'day',...data.daily_status}]:[])
  const action=changed&&!subscribed?'确认取消全部订阅':'确认保存个人订阅'
  async function save(){
    if(!changed||busy)return
    const next={...current,revision:current.revision+1}
    wait(true)
    try{
      const result=await post(reportPath,saveSchedule(current))
      if(!sameSchedule(result,next))return fail(conflict)
      // Only confirm the change after a fresh read of the same binding and revision.
      setDraft(null)
      verify(next)
      retry()
    }catch(e){fail(e.status===409?conflict:e.message)}
    finally{wait(false)}
  }
  return <fieldset className="stack ea-reports" disabled={busy}>
    <legend>千川广告消耗日报</legend>
    <div className="between"><strong>昨日全域消耗</strong>
      <Tag tone={data.day?'green':'gray'}>{data.day?'日报已订阅':'日报未订阅'}</Tag></div>
    <p>汇总你有权查看的全部千川账户，含全域消耗、较前日增减和有消耗账户数。以下均为北京时间。</p>
    <label className="ea-daily"><input type="checkbox" checked={current.day}
      onChange={e=>update({day:e.target.checked,...(!e.target.checked?{daily_time:data.daily_time}:{})})}/>
      每天 {current.daily_time||'09:30'} 起收昨日消耗</label>
    {current.daily_time!==undefined&&current.day&&<label className="ea-clock">开始推送时间
      <select value={current.daily_time} onChange={e=>update({daily_time:e.target.value})}>
        {dailyTimes.map(time=><option key={time} value={time}>{time}</option>)}
      </select></label>}
    <p>数据未报齐时每 15 分钟复查，最晚至 23:45。报齐后即使消耗为 0 元也会推送。</p>
    <div className="ea-extra">{reportOptions.slice(1).map(([key,label])=>
      <label key={key}><input type="checkbox" checked={current[key]}
        onChange={e=>update({[key]:e.target.checked})}/>{label}</label>)}</div>
    {data.low_balance!==undefined&&(data.low_balance_available===true||data.low_balance)&&<>
      <label className="ea-daily"><input type="checkbox" checked={current.low_balance}
        onChange={e=>update({low_balance:e.target.checked})}/>接收千川低余额预警</label>
      {data.low_balance_available===true?
        <p>每天 09:30 至 23:45 每 15 分钟检查一次。单户余额低于近 7 个完整自然日日均消耗的两倍时，私聊提醒本人，每户每天最多一次。跳过余额过期、数据不全或归属待核的账户。</p>:
        <p className="ea-alert">当前无广告明细权限，预警暂停。可取消勾选后保存退订。</p>}
    </>}
    {changed&&<p className="ea-status" role="status">{current.day?'保存后将从每天 '+(current.daily_time||'09:30')+' 开始检查昨日消耗。':data.day?'保存后将停发日报。':'日报保持关闭。'}
      {current.low_balance!==data.low_balance&&(current.low_balance?'保存后将启用低余额预警。':'保存后将停发低余额预警。')}</p>}
    <div className="row">
      <Button kind="primary" disabled={!changed} onClick={save}>{busy?'保存中…':action}</Button>
      {changed?<Button onClick={()=>setDraft(null)}>撤销修改</Button>:<Button kind="link" onClick={reload}>刷新状态</Button>}
    </div>
    {!changed&&data.day&&<div><Button kind="link" onClick={()=>update({day:false})}>停订消耗日报</Button></div>}
    {expected&&<p className="ea-status" role="status">{subscribed?'已保存个人订阅。':'已取消全部千川报表订阅。'}</p>}
    <ReportReceipts rows={receipts}/>
  </fieldset>
}
