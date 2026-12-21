import React,{useState} from 'react'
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

function Connect({retry}){
 const [busy,setBusy]=useState(false),[error,setError]=useState('')
 async function submit(event){
  event.preventDefault()
  if(busy)return
  const f=event.currentTarget.elements
  setBusy(true);setError('')
  try{
   const pending=post(endpoint,{action:'configure',company:f.company.value.trim(),app_id:f.appId.value.trim(),
      app_secret:f.appSecret.value.trim(),confirm:f.confirm.checked})
   f.appSecret.value=''
   f.confirm.checked=false
   await pending
   retry()
  }catch(e){setError(e.message)}
  finally{setBusy(false)}
 }
 return <>
  <div className="fs-instructions">
   <h3>1　准备本企业的飞书应用</h3>
   <ol>
    <li>登录<a href="https://open.feishu.cn/app" target="_blank" rel="noopener noreferrer">飞书开发者后台 ↗</a>，切换到本企业，创建企业自建应用，添加「机器人」能力。</li>
    <li>在「权限管理」申请以应用身份发消息（<code>im:message:send_as_bot</code>），并确认可读取企业信息。</li>
    <li>在「安全设置」中添加下面的重定向地址。将使用 ERP 的员工加入可用范围，创建版本并完成审核发布。</li>
   </ol>
   <CopyAddress label="重定向地址" value={location.origin+'/auth/employee/feishu/callback'}/>
  </div>
  <form className="fs-connect" method="post" onSubmit={submit} autoComplete="off">
    <h3>2　核对企业并接入</h3>
    <p>仅首次接入时填写。请从应用的「凭证与基础信息」复制，密钥只在此页填写，请勿通过聊天转发。</p>
    <label>飞书企业全称<input name="company" placeholder="与飞书中的企业名称完全一致" required maxLength={128}/></label>
    <label>App ID<input name="appId" required maxLength={132} spellCheck={false} placeholder="cli_…"/></label>
    <label>App Secret<input name="appSecret" type="password" autoComplete="new-password" required minLength={8} maxLength={256} placeholder="验证后不回显"/></label>
    <label className="fs-check"><input type="checkbox" name="confirm" required/>我确认该应用属于本企业，接入后员工分别扫码、自选订阅。</label>
    {error&&<div role="alert" className="ea-alert">{error}</div>}
    <Button type="submit" disabled={busy} kind="primary">{busy?'正在核对企业与机器人…':'验证并接入本企业飞书'}</Button>
  </form>
 </>
}

function Checks({open}){
 const {data,error,loading,retry}=useRead(endpoint)
 const flags=data?.setup
 if(loading)return <p role="status">正在检查应用配置…</p>
 if(error||!flags)return <p>未读取到配置状态。<Button onClick={retry}>重新检查</Button></p>
 if(!flags.personal)return <p>请使用个人管理员账号检查企业接入。</p>
 const items=[
  ['企业应用',flags.configured,'等待接入'],
  ['正式站地址',flags.site||flags.managed,'请从配置的正式站打开'],
  ['机器人发送服务',flags.bot,'尚未配置'],
  ['定时报表',flags.reports,'尚未配置'],
  ['本人千川报表权限',flags.ads,'请核对岗位权限']
 ]
 return <div className="stack fs-setup">
   {flags.managed&&!flags.configured&&<Connect retry={retry}/>}
   <CopyAddress label="管理员设置入口" value={location.origin+'/#feishu-setup'}/>
   {!flags.managed&&!flags.configured&&<p>请让运维人员在正式站启用企业接入服务，再回来配置机器人。</p>}
   {flags.configured&&<><h3>{flags.company||'企业飞书'} · 已接入</h3>
    <p>请先用自己的 ERP 账号扫码核对。将下方入口转给员工，员工可自选千川消耗日报、经营周报和月报。默认全部关闭，只发给本人。</p>
    <CopyAddress label="员工扫码入口" value={location.origin+'/#feishu'}/>
    <div><Button kind="primary" onClick={open}>我的飞书 · 扫码或管理订阅</Button></div></>}
   <div className="between"><h3>接入检查</h3><Button onClick={retry}>重新检查</Button></div>
   {items.map(([name,ok,hint])=><div className="between" key={name}><strong>{name}</strong><Tag tone={ok?'green':'amber'}>{ok?'已配置':hint}</Tag></div>)}
   <p>定时任务最近检查（北京时间）　{flags.last_check||'暂无记录'}。实际送达请在个人飞书私聊中确认。</p>
 </div>
}

export default function FeishuReadiness({session,open}){
 if(session.role!=='admin')return <p>仅 ERP 管理员可以接入企业应用。请切换到管理员账号。</p>
 return session.localContext?<p>本地账套不发送正式消息，请在正式站检查飞书接入。</p>:<Checks open={open}/>
}
