import React,{useEffect,useRef,useState} from 'react'
import {Drawer,Button} from './ui.jsx'
import {UsagePanel} from './AIUsage.jsx'
import {post} from './liveApi.js'

const rates=[['uncached','普通输入'],['cached','缓存命中'],['output','输出']]
function Prices({prices,model,save,busy}){
 const [values,set]=useState(Object.fromEntries(rates.map(([k])=>[k,prices[k]??''])))
 const empty=rates.every(([k])=>!values[k].trim())
 const valid=empty||rates.every(([k])=>/^(0|[1-9]\d{0,5})(\.\d{1,6})?$/.test(values[k].trim()))
 const changed=rates.some(([k])=>(prices[k]??'')!==values[k].trim())
 function submit(){
  const terms=Object.fromEntries(rates.map(([k])=>[k,values[k].trim()||null]))
  save({usage:'prices',revision:prices.revision,...terms})
 }
 return <details>
  <summary>维护费率 · {model} · {prices.output==null?'未设置':'已设置'}</summary>
  <div className="stack">
   <small>按人民币元 / 百万 Token 填写。保存后仅用于之后的请求，历史估价保留。全部留空可暂停估价。</small>
   {rates.map(([k,label])=><label key={k}>{label}
    <input inputMode="decimal" maxLength={13} placeholder="未设置" disabled={busy}
     value={values[k]} onChange={e=>set({...values,[k]:e.target.value})}/>
   </label>)}
   {!valid&&<small>请完整填写三项非负单价，最多六位小数，或全部清空。</small>}
   <Button kind="primary" disabled={!valid||!changed||busy} onClick={submit}>{empty?'停止估价':'保存费率'}</Button>
  </div>
 </details>
}

export default function AgentUsage({close}){
 const [report,set]=useState(null),[id,choose]=useState(),[error,fail]=useState(''),[message,tell]=useState('')
 const [busy,wait]=useState(false)
 const current=useRef(null)
 async function load(body={usage:'report'},note=''){
  current.current?.abort()
  const c=new AbortController();current.current=c
  wait(true);fail('');tell('')
  try{
   const data=await post('/api/agent/chat',body,{signal:c.signal})
   if(!c.signal.aborted){set(data);tell(note)}
  }catch(e){
   if(!c.signal.aborted){
    if([401,403].includes(e.status))set(null)
    fail(e.message)
   }
  }finally{if(!c.signal.aborted)wait(false)}
 }
 useEffect(()=>{load();return ()=>current.current?.abort()},[])
 return <Drawer title="用量与费用" subtitle="本周 · 北京时间" onClose={close}>
  <div className="stack ea-block">
   {busy&&<small role="status">正在核对用量…</small>}
   {message&&<small role="status">{message}</small>}
   {error&&<p role="alert">{error} <Button kind="link" onClick={()=>load()}>重新核对</Button></p>}
   {report&&<>
    <UsagePanel report={report} id={id} choose={choose} refresh={note=>load(undefined,note)}/>
    {report.admin&&<Prices key={report.prices.revision} prices={report.prices} model={report.model}
      busy={busy} save={values=>load(values,'已更新费率，后续调用按新费率估算。')}/>}
    <small>一次提问可能触发多次模型请求。本地查询、打开已保存报表和定时刷新不调用模型。</small>
   </>}
  </div>
 </Drawer>
}
