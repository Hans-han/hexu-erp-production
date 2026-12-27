import React,{useEffect,useState} from 'react'
import {post} from './liveApi.js'

export function reportChannel(w){
 return w.rehearsal?'飞书演练':w.feishu?'个人飞书':'站内提醒'
}

export function ScheduleForm({token,time,done}){
 const [data,set]=useState(null),[clock,when]=useState(time||'09:00'),[minimum,threshold]=useState('0')
 const [channel,choose]=useState('inbox'),[error,fail]=useState(''),[busy,saving]=useState(false)
 useEffect(()=>{
  const controller=new AbortController()
  post('/api/agent/chat',{focus:'list'},{signal:controller.signal}).then(d=>{
   if(controller.signal.aborted)return
   const w=d.watches.find(v=>v.ref===token)
   if(w){
    when(time||w.clock);threshold(String(w.minimum))
    choose(w.feishu?'feishu':w.rehearsal?'preview':'inbox')
   }
   set({...d,editing:!!w})
  }).catch(e=>{if(!controller.signal.aborted)fail(e.message)})
  return ()=>controller.abort()
 },[token,time])
 const valid=/^[0-9]{1,8}$/.test(minimum)&&Number(minimum)<=10000000&&/^([01]\d|2[0-3]):[0-5]\d$/.test(clock)
 async function save(){
  if(busy||!valid||unavailable)return
  saving(true);fail('')
  try{
   const r=await post('/api/agent/chat',{focus:'schedule',ref:token,clock,minimum:Number(minimum),feishu:channel==='feishu',preview:channel==='preview'})
   const w=r.watches.find(i=>i.ref===token)
   window.dispatchEvent(new Event('hexu:watch'))
   done('已收藏 · 每天 '+w.clock+' · '+reportChannel(w)+'。可在工作台查看。')
  }catch(e){fail(e.message)}finally{saving(false)}
 }
 const unavailable=channel==='feishu'&&!data?.feishuReady||channel==='preview'&&!data?.previewReady
 return <fieldset className="fc-config fc-subscribe" disabled={busy}>
  {!data&&!error&&<small>读取订阅设置…</small>}
  {data&&<>
   <label>每天（北京时间）<input type="time" value={clock} onChange={e=>when(e.target.value)}/></label>
   <label>订单数达到多少时提醒<input type="number" min="0" max="10000000" value={minimum} onChange={e=>threshold(e.target.value)}/></label>
   <label>接收方式<select value={channel} onChange={e=>choose(e.target.value)}>
    <option value="inbox">站内提醒</option>
    {(data.previewReady||channel==='preview')&&<option disabled={!data.previewReady} value="preview">本机模拟飞书投递</option>}
    <option disabled={!data.feishuReady} value="feishu">发送到我的飞书</option>
   </select></label>
   <small>{data.workerAlive?'后台运行中，关闭页面仍会检查。':'后台尚未就绪，请先确认服务已启动。'}填 0 每天提醒。按最新可用快照计算。</small>
   {data.editing&&<small>今天已完成的报告不会重复发送。</small>}
   {!valid&&<small role="alert">请填写时分和 0 到 10000000 的整数单量。</small>}
   {data.feishuNote&&<small>{data.feishuNote}</small>}
   {channel==='feishu'&&<strong>只发给本人已验证的飞书，包含单数、明细行、件数和销售额。</strong>}
   <button type="button" disabled={unavailable||!valid} onClick={save}>{busy?'保存中…':data.editing?'更新订阅':channel==='feishu'?'确认并开启飞书推送':'确认并收藏'}</button>
  </>}
  {error&&<small role="alert">{error}</small>}
 </fieldset>
}
export function ScheduleList({data,read,stop}){
 return <div className="fc-config">
  <div className="between"><strong>{data.workerAlive?'后台运行中':'后台待确认'}</strong><small>北京时间 · {data.watches.length} 个订阅</small></div>
  <small>{data.workerAlive?'保持 ERP 服务运行即可，关闭浏览器不影响任务。':'请检查后台任务进程。'} {data.feishuNote}</small>
  {!data.watches.length&&<span>在 AI 侧栏打开订单报表，点击「设置定时报告」。</span>}
  {data.watches.map(w=><article key={w.ref} className="fc-watch">
   <div className="between"><button className="fc-link" onClick={()=>read(w)}>{w.unread?'● ':''}{w.text}</button>
   <button className="fc-link" onClick={()=>{if(window.confirm('停用这份定时报告？收藏仍会保留。'))stop(w.ref)}}>停用</button></div>
   <div>每天 {w.clock} · {reportChannel(w)}{w.minimum?' · ≥ '+w.minimum+' 单':''}</div>
   <small>{w.state} {w.checkedAt} {w.note}</small>
   {w.preview&&<details><summary>查看投递内容</summary><pre>{w.preview}</pre></details>}
  </article>)}
 </div>
}
