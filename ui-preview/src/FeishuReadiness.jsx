import React,{useEffect,useRef,useState} from 'react'
import qrCode from 'qrcode-generator'
import {Button,Tag} from './ui.jsx'
import {post,useRead} from './liveApi.js'
import './feishuSetup.css'

const endpoint='/api/employee/feishu'

function CopyAddress({label,value}){
 const [note,setNote]=useState('')
 async function copy(){
  try{await navigator.clipboard.writeText(value);setNote('已复制')}
  catch{setNote('请选中地址复制')}
 }
 return <div className="fs-address"><div className="between"><strong>{label}</strong>
   <Button kind="link" onClick={copy}>{note||'复制地址'}</Button></div><code>{value}</code></div>
}

function AppSettings(){
 return <div className="fs-instructions">
   <h3>绑定前，请核对飞书设置</h3>
   <ol>
    <li>进入<a href="https://open.feishu.cn/app" target="_blank" rel="noopener noreferrer">飞书开发者后台 ↗</a>，打开要接入的应用，在「安全设置」中添加下方重定向地址。</li>
    <li>启用「机器人」，确认应用能读取企业信息（<code>tenant:tenant:readonly</code>）、以应用身份发消息（<code>im:message:send_as_bot</code>）。</li>
    <li>确认接收人已在应用可用范围内。若飞书要求审批，请提交版本并等待审核发布。</li>
   </ol>
   <CopyAddress label="个人绑定重定向地址" value={location.origin+'/auth/employee/feishu/callback'}/>
  </div>
}

// Only a live registration or a write needs protection. Read-only checks and
// ordinary browsing can be left without cancelling any operation.
function useSetupGuard(guard,busy,scanning=false){
 React.useLayoutEffect(()=>{
  if(!guard||(!busy&&!scanning))return
  const canLeave=()=>!busy&&window.confirm('离开将取消本次飞书机器人配置。确定离开吗？')
  guard.current=canLeave
  return ()=>{if(guard.current===canLeave)guard.current=null}
 },[guard,busy,scanning])
}

function Manual({retry,back,guard}){
 const [busy,setBusy]=useState(false),[error,setError]=useState('')
 useSetupGuard(guard,busy)
 async function submit(event){
  event.preventDefault()
  if(busy)return
  const f=event.currentTarget.elements
  if(!f.confirm.checked)return
  setBusy(true);setError('')
  try{
   const pending=post(endpoint,{action:'configure',app_id:f.appId.value.trim(),
      app_secret:f.appSecret.value.trim(),confirm:f.confirm.checked})
   f.appSecret.value=''
   f.confirm.checked=false
   await pending
   retry()
  }catch(e){setError(e.message)}
  finally{setBusy(false)}
 }
 return <>
  <div><Button kind="link" onClick={back} disabled={busy}>← 返回扫码配置</Button></div>
  <AppSettings/>
  <form className="fs-connect" method="post" onSubmit={submit} autoComplete="off">
    <h3>手动接入已有自建应用</h3>
    <p>请核对飞书账号，从目标应用的「凭证与基础信息」复制以下两项。请勿通过聊天转发密钥。</p>
    <label>App ID<input name="appId" required maxLength={132} spellCheck={false} placeholder="cli_…"/></label>
    <label>App Secret<input name="appSecret" type="password" autoComplete="new-password" required minLength={8} maxLength={256} placeholder="验证后不回显"/></label>
    <label className="fs-check"><input type="checkbox" name="confirm" required/>我已核对应用归属，确认有权将此应用接入 ERP。</label>
    {error&&<div role="alert" className="ea-alert">{error}</div>}
    <Button type="submit" disabled={busy} kind="primary">{busy?'正在验证应用与机器人…':'验证并接入飞书'}</Button>
  </form>
 </>
}

// Keep the short-lived authorization URL out of the DOM, logs and storage.
function registrationCode(url){
 if(typeof url!=='string'||!/^https:\/\/open\.feishu\.cn\/page\/cli\?[A-Za-z0-9_&+.%=-]{1,1400}$/.test(url))return null
 try{
  const params=new URL(url).searchParams
  if(params.getAll('user_code').length!==1||!/^[A-Za-z0-9_-]{4,128}$/.test(params.get('user_code')))return null
  if([...params.keys()].some(key=>!['user_code','from','tp','source','name','createOnly','addons'].includes(key)))return null
  const qr=qrCode(0,'M')
  qr.addData(url)
  qr.make()
  const n=qr.getModuleCount()
  let d=''
  for(let y=0;y<n;y++)for(let x=0;x<n;x++)if(qr.isDark(y,x))d+='M'+x+' '+y+'h1v1h-1z'
  return {d,size:n+8}
 }catch{return null}
}

export function registrationStep(previous,next,now=Date.now()){
 const invalid=()=>{throw Error('无法核对本次授权，请取消后重新配置。')}
 if(!next||previous?.id&&next.id&&previous.id!==next.id)invalid()
 const {stage,id,message}=next
 if(['expired','failed','cancelled','complete'].includes(stage))return {stage,message}
 if(!['waiting','blocked'].includes(stage)||typeof id!=='string'||!id||!Number.isFinite(next.expires_in))invalid()
 if(next.expires_in<=0)return {stage:'expired'}
 // A later poll may update the interval, but must never swap the displayed QR.
 const scanned=stage==='blocked'||next.scanned===true||previous?.scanned===true
 const code=scanned?null:(previous?.id?previous.code:registrationCode(next.url))
 if(!scanned&&!code)invalid()
 const deadline=now+next.expires_in*1000
 return {stage,id,message,code,scanned,interval:Math.max(1,Number(next.interval)||5)*1000,
   deadline:previous?.stage==='waiting'&&code?Math.min(previous.deadline,deadline):deadline}
}

export function RegistrationStatus({job}){
 const [now,setNow]=useState(Date.now)
 useEffect(()=>{
  const tick=setInterval(()=>setNow(Date.now()),1000)
  return ()=>clearInterval(tick)
 },[])
 const {code,deadline,message,stage}=job
 const blocked=stage==='blocked'
 const seconds=Math.max(0,Math.ceil((deadline-now)/1000))
 return <div className="fs-scan">
   <h3>{code?'请用目标飞书账号扫码':'已扫码，等待完成配置'}</h3>
   {code&&seconds>0&&<svg viewBox={'-4 -4 '+code.size+' '+code.size} shapeRendering="crispEdges"
      role="img" aria-label="飞书机器人配置二维码"><path d={code.d}/></svg>}
   <p role="status">{message||(code?'请在手机上核对账号和权限后授权，请勿转发二维码。':blocked?'请先完成飞书审批，再回到此处检测。':'正在验证应用与机器人，请稍候。')}</p>
   <span role="timer">{code?'二维码':'本次授权'}剩余 {Math.floor(seconds/60)} 分 {seconds%60} 秒</span>
   {blocked&&<AppSettings/>}
   <p>请保持页面打开。要终止接入，请点击「取消配置」。</p>
 </div>
}

function Connect({retry,setActive,setChecks,setEditing,guard}){
 const [manual,setManual]=useState(false)
 const [job,setJob]=useState(null),[busy,setBusy]=useState(''),[error,setError]=useState('')
 const request=useRef(null),activeId=useRef(null)
 useSetupGuard(guard,!!busy,!!job?.id)
 useEffect(()=>()=>{
   request.current?.abort()
   if(activeId.current)post(endpoint,{action:'setup_cancel',id:activeId.current}).catch(()=>{})
 },[])
 async function run(action){
  if(request.current)return
  const controller=new AbortController()
  request.current=controller
  setBusy(action);setError('');setActive(true)
  const start=action==='setup_start'
  try{
   const body=start?{action,confirm:true}:{action,id:job.id}
   const {registration}=await post(endpoint,body,{signal:controller.signal})
   if(controller.signal.aborted)return
   const next=registrationStep(start?null:job,registration)
   setEditing(false)
   activeId.current=next.id
   setJob(next)
   if(next.stage==='complete'){setChecks(registration.checks);retry()}
  }catch(e){
   if(!controller.signal.aborted)setError(e.message)
  }finally{
   if(!controller.signal.aborted){
    request.current=null
    setBusy('');setActive(Boolean(activeId.current))
   }
  }
 }
 useEffect(()=>{
  if(!job?.id||busy)return
  const expires=Math.max(0,job.deadline-Date.now())
  const delay=job.stage==='waiting'&&!error?Math.min(job.interval,expires):expires
  const timer=setTimeout(()=>{
   if(request.current)return
   if(Date.now()>=job.deadline){
    activeId.current=null
    setActive(false);setJob({stage:'expired'});setError('')
   }else run('setup_poll')
  },delay)
  return ()=>clearTimeout(timer)
 },[job,busy,error])
 if(manual)return <Manual {...{retry,guard}} back={()=>{setManual(false);setEditing(false)}}/>
 if(job?.id)return <div className="fs-connect">
   <RegistrationStatus job={job}/>
   {error&&<p role="alert">{error}</p>}
   {(job.stage==='blocked'||error)&&<Button kind="primary" disabled={!!busy} onClick={()=>run('setup_poll')}>
    {busy==='setup_poll'?'正在检测…':error?'重新检测':'我已处理，重新检测'}</Button>}
   <Button disabled={!!busy} onClick={()=>run('setup_cancel')}>{busy==='setup_cancel'?'正在取消…':'取消配置'}</Button>
 </div>
 const failed=job?.stage==='expired'||job?.stage==='failed'
 return <form className="fs-connect" method="post" autoComplete="off" onChange={event=>{
   setEditing(event.currentTarget.elements.confirm.checked)
 }} onSubmit={event=>{
   event.preventDefault()
   if(!busy&&event.currentTarget.elements.confirm.checked)run('setup_start')
 }}>
   <h3>首次接入飞书</h3>
   <Button kind="link" disabled={!!busy} onClick={()=>{setEditing(true);setManual(true)}}>已有应用，手动接入</Button>
   <p>新建机器人请先在手机上切换到要接入的飞书账号。扫码后授权读取企业信息、核对应用配置和发送消息。</p>
   <p>ERP 自动读取组织名称，仅用于显示。每个站点只接入一个应用，接入后不会自动发消息或订阅报表。</p>
   <label className="fs-check"><input type="checkbox" name="confirm" required disabled={!!busy}/>我确认有权在此账号下创建并接入飞书机器人。</label>
   {(error||failed)&&<p role="alert">{error||job.message||(job.stage==='expired'?'本次授权已过期，请重新扫码。':'未完成授权，请重试。')}</p>}
   {job?.stage==='cancelled'&&<p role="status">{job.message||'已取消本次配置。'}</p>}
   <Button type="submit" disabled={!!busy} kind="primary">{busy?'正在生成二维码…':failed?'重新生成二维码':'扫码配置机器人'}</Button>
 </form>
}

export function ProviderChecks({checks,setChecks,setActive}){
 const [busy,setBusy]=useState(false),[error,setError]=useState('')
 const current=useRef(null)
 useEffect(()=>()=>current.current?.abort(),[])
 async function check(){
  if(current.current)return
  const controller=new AbortController()
  current.current=controller
  setBusy(true);setActive(true);setError('');setChecks(null)
  try{
   const value=await post(endpoint,{action:'setup_check'},{signal:controller.signal})
   if(!controller.signal.aborted)setChecks(value.checks)
  }catch(e){if(!controller.signal.aborted)setError(e.message)}
  finally{current.current=null;if(!controller.signal.aborted){setBusy(false);setActive(false)}}
 }
 return <div className="fs-provider">
   <div className="between"><h3>飞书应用权限</h3>
    <Button disabled={busy} onClick={check}>{busy?'正在检测…':'检测飞书权限'}</Button></div>
   <div role="status">{[['send','机器人发消息','缺少权限'],['redirect','个人绑定重定向地址','未添加'],['upload','Excel 文件上传（选配）','缺少权限']].map(([key,label,hint])=>
    <div className="between" key={key}>{label}<Tag tone={checks?.[key]===true?'green':'amber'}>
     {checks?.[key]===true?'已核对':checks?.[key]===false?hint:'未核实'}</Tag></div>)}</div>
   {error&&<p role="alert">{error}</p>}
   {checks&&checks.upload!==true&&<p>如需发送 Excel 明细，请在飞书后台核对应用权限 <code>im:resource</code> 并发布。仅收卡片无需此项。</p>}
   {checks&&(checks.send==null||checks.redirect==null)&&<p>部分设置无法自动核实，请在飞书后台手动核对，或检查应用自身管理权限（application:application:self_manage）。</p>}
 </div>
}

function Checks({open,guard}){
 const [active,setActive]=useState(false)
 const [editing,setEditing]=useState(false)
 const {data,error,loading,retry,stale}=useRead(endpoint,{auto:true,paused:active||editing})
 const [checks,setChecks]=useState(null)
 const flags=data?.setup
 if(loading)return <p role="status">正在检查应用配置…</p>
 if(error||!flags)return <p>未读取到配置状态。<Button onClick={retry}>重试</Button></p>
 if(!flags.personal)return <p>请使用 ERP 个人管理员账号检查飞书接入。</p>
 const items=[
  ['飞书应用',flags.configured,'等待接入'],
  ['正式站地址',flags.site||flags.managed,'请从配置的正式站打开'],
  ['机器人发送服务',flags.bot,'尚未配置'],
  ['定时报表',flags.reports,'尚未配置'],
  ['本人千川报表权限',flags.ads,'请核对岗位权限']
 ]
 return <div className="stack fs-setup">
   {flags.managed&&!flags.configured&&<Connect retry={()=>{setEditing(false);retry()}} {...{setActive,setChecks,setEditing,guard}}/>}
   {!active&&<CopyAddress label="管理员设置入口" value={location.origin+'/#feishu-setup'}/>}
   {!flags.managed&&!flags.configured&&<p>请让运维人员在正式站启用飞书接入服务，再回来配置机器人。</p>}
   {flags.configured&&<><h3 role="status">{flags.company||'飞书应用'} · 已接入</h3>
    {flags.managed&&<ProviderChecks checks={checks} setChecks={setChecks} setActive={setEditing}/>}
    {checks?.redirect!==true&&<AppSettings/>}
    <p>请先用本人账号扫码绑定。只有同一飞书组织内可使用该应用的账号能绑定。千川日报、周报和月报默认全部关闭，只发给本人。</p>
    <CopyAddress label="员工扫码入口" value={location.origin+'/#feishu'}/>
    <div><Button kind="primary" onClick={open}>我的飞书 · 扫码或管理订阅</Button></div></>}
   <h3>接入检查</h3>
   {stale&&<small role="status">接入状态暂未更新，显示上次检查结果。</small>}
   {items.map(([name,ok,hint])=><div className="between" key={name}><strong>{name}</strong><Tag tone={ok?'green':'amber'}>{ok?'已配置':hint}</Tag></div>)}
   <p>定时任务最近检查（北京时间）　{flags.last_check||'暂无记录'}。接入检查只核对配置，不发送测试消息。实际送达请在个人飞书私聊中确认。</p>
 </div>
}

export default function FeishuReadiness({session,open,guard}){
 if(session.role!=='admin')return <p>仅 ERP 管理员可以接入飞书应用。请切换到管理员账号。</p>
 return session.localContext?<p>本地账套不发送正式消息，请在正式站检查飞书接入。</p>:<Checks open={open} guard={guard}/>
}
