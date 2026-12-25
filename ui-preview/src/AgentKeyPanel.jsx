import React,{useEffect,useRef,useState} from 'react'
import {IconKey} from '@tabler/icons-react'
import {Button,Tag} from './ui.jsx'
import {post} from './liveApi.js'

const keyPath='/api/agent/key'
const messages={status:'暂时无法读取密钥状态。',save:'保存未确认，请刷新状态后再决定是否重试。',
 test:'未能验证密钥，请核对密钥和服务状态。',remove:'移除未确认，请刷新状态后再检查。'}

export default function AgentKeyPanel(){
 const [open,setOpen]=useState(false),[state,setState]=useState(null),[action,setAction]=useState(''),[feedback,setFeedback]=useState(null),[confirm,setConfirm]=useState(false)
 const input=useRef(null),request=useRef(null)
 useEffect(()=>()=>request.current?.abort(),[])
 async function operate(next){
  if(request.current)return
  const key=next==='save'?input.current?.value.trim():''
  if(next==='save'){
   if(input.current)input.current.value=''
   if(!key){setFeedback({error:true,text:'请输入新的 DeepSeek API Key。'});return}
  }
  const ticket=new AbortController();request.current=ticket
  setAction(next);setFeedback(null);setConfirm(false)
  try{
   const result=await post(keyPath,{action:next,...(key?{key}:{})},{signal:ticket.signal})
   if(ticket.signal.aborted)return
   setState({configured:result.configured===true,verified:result.verified===true,override:result.source==='本次管理员配置'})
   if(next==='save')setFeedback({text:result.configured?'密钥已保存，仅本次服务运行有效。':'未启用模型密钥。'})
   if(next==='test')setFeedback({error:result.verified!==true,text:result.verified?'测试通过。':'测试未通过。'})
   if(next==='remove')setFeedback({text:result.configured?'仍有可用配置，请核对当前状态。':'已停用当前联调服务的模型密钥。'})
  }catch{
   if(!ticket.signal.aborted)setFeedback({error:true,text:messages[next]})
  }finally{
   if(request.current===ticket){request.current=null;setAction('')}
  }
 }
 return <div className="agent-key">
  <Button kind="link" aria-expanded={open} onClick={()=>{
   if(open&&input.current)input.current.value=''
   setOpen(!open)
   if(!open&&!state)operate('status')
  }}><IconKey size={16} aria-hidden="true"/>模型密钥 · 管理员</Button>
  {open&&<section aria-label="模型密钥管理" className="agent-key-panel">
   <div className="between"><strong>DeepSeek API Key</strong><Tag tone={state?.configured?'green':'gray'}>{state?state.configured?(state.verified?'已验证':'已配置'):'未配置':'状态待核'}</Tag></div>
   <p>{state?.configured&&(state.override?'本次管理员配置。':'当前使用本机已有凭据。')} 新密钥只在当前联调服务端使用，员工看不到，不写入磁盘。</p>
   <form className="agent-key-form" onSubmit={e=>{e.preventDefault();operate('save')}}>
    <label>新 API Key<input ref={input} type="password" autoComplete="off" spellCheck={false} maxLength={256} disabled={!!action} placeholder="填入新密钥以替换"/></label>
    <Button kind="primary" type="submit" disabled={!!action}>{action==='save'?'保存中…':'保存密钥'}</Button>
   </form>
   <div className="row ea-examples">
    <Button kind="soft" disabled={!!action||!state?.configured} onClick={()=>operate('test')}>{action==='test'?'测试中…':'测试连接'}</Button>
    <Button kind="soft" disabled={!!action} onClick={()=>operate('status')}>刷新状态</Button>
    <Button kind="link" disabled={!!action||!state?.configured} onClick={()=>setConfirm(!confirm)}>移除密钥</Button>
   </div>
   {confirm&&<div className="agent-key-confirm"><span>确认停用此联调服务的模型密钥？</span><Button kind="soft" onClick={()=>setConfirm(false)}>取消</Button><Button kind="primary" onClick={()=>operate('remove')}>确认停用</Button></div>}
   {feedback&&<p role={feedback.error?'alert':'status'} className={feedback.error?'ea-alert':'agent-key-feedback'}>{feedback.text}</p>}
  </section>}
 </div>
}
