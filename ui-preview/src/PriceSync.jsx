import React,{useEffect,useId,useRef,useState} from 'react'
import {Button,money,Tag} from './ui.jsx'
import {post} from './liveApi.js'

const endpoint='/api/sales-desk'
const labels={internal_pending:'待内部审批',internal_approved:'内部已批准',idle:'未申请',reading:'正在读取原价',pending:'待审批',approved:'已批准 · 待回写',queued:'已排队',
 sending:'正在同步',checking:'正在回读',review:'需复核',verified:'已回读一致',rejected:'已驳回或撤回',stale:'已失效',blocked:'已拦截'}
const waiting=['reading','queued','sending','checking']
const held=[...waiting,'pending','approved','review']
const cents=n=>Number.isSafeInteger(n)&&n>=0
const consistent=s=>cents(s?.price)&&s.price===s.observed
export const priceLocked=s=>s?.locked||held.includes(s?.state)
export const priceStatus=s=>s?.state==='verified'&&!consistent(s)?labels.review:labels[s?.state]||'未同步吉客云'

// The one-shot capability never enters storage, URLs, exports, or React state.
export function usePriceSync(version,retry){
 const active=useRef(null)
 const [task,set]=useState(null)
 function close(reason=''){
   const item=active.current
   if(!item||!['arm','armed'].includes(item.verb))return
   active.current=null
   if(item.token)disarm(item)
   set(reason?{key:item.body.key,info:reason}:null)
 }
 function disarm(item){
   // Local cancellation is immediate. An unreachable server independently expires the token.
   post(endpoint,{action:'price_disarm',...item.body,token:item.token}).catch(()=>{})
 }
 useEffect(()=>{
   const cancel=()=>close('本次回写已关闭，未发送调价。')
   const hide=()=>{if(document.hidden)cancel()}
   document.addEventListener('visibilitychange',hide)
   window.addEventListener('blur',cancel)
   window.addEventListener('pagehide',cancel)
   return ()=>{
     document.removeEventListener('visibilitychange',hide)
     window.removeEventListener('blur',cancel)
     window.removeEventListener('pagehide',cancel)
     if(active.current?.verb==='armed')disarm(active.current)
     active.current=null
   }
 },[])
 useEffect(()=>{
   if(!task?.expiry)return
   const timer=setTimeout(()=>close('本次回写已过期，请重新开启。'),Math.max(0,task.expiry-Date.now()))
   return ()=>clearTimeout(timer)
 },[task?.expiry])
 async function run(row,verb){
   const {key,sync:s}=row, prior=active.current
   const body={version,key:['reject','cancel'].includes(verb)?(s.key||key):key,...(verb==='review'?{original:row.remote_price}:verb==='request'?{}:{request_id:s.id})}
   const started=Date.now()
   if(verb==='send'){
     if(prior?.verb!=='armed'||prior.body.key!==key||prior.body.request_id!==s.id||prior.body.version!==version)return
     if(document.hidden||started>=prior.expiry){close('本次回写已失效，请重新开启。');return}
     body.token=prior.token
     body.confirmed=true
   }else if(prior)return
   const item={body,verb}
   active.current=item
   set({key,verb})
   try{
     const reply=await post(endpoint,{action:'price_'+verb,...body})
     if(verb==='arm'&&typeof reply.token==='string'&&reply.token)item.token=reply.token
     if(active.current!==item){if(item.token)disarm(item);return}
     if(reply.ok!==true)throw Error('未确认操作结果。')
     if(verb==='arm'){
       if(!item.token||!Number.isSafeInteger(reply.ttl)||reply.ttl<=0)throw Error('未获得有效的一次性授权。')
       item.verb='armed'
       item.expiry=started+Math.min(90,reply.ttl)*1000
       if(document.hidden||Date.now()>=item.expiry){close('本次回写已失效，请重新开启。');return}
       set({key,verb:'armed',expiry:item.expiry})
     }else{
       // Never infer success from acceptance. Render the freshly read server state.
       retry()
     }
   }catch(e){
     if(active.current!==item)return
     if(item.token)disarm(item)
     active.current=null
     set({key,error:verb==='send'?'回写结果未确认，请刷新进度或重新回读，勿重复提交。':e.message||'请刷新进度后再试。'})
   }
 }
 return {task,run,close,retry}
}

function Switch({on=false,disabled,click,info}){
 return <button type="button" className="sp-switch" role="switch" aria-checked={on} aria-describedby={info} disabled={disabled} onClick={click}>
   <span aria-hidden="true"/>本次回写
 </button>
}

export function SyncInfo({gateway,reference}){
 const off=!gateway?.enabled||!gateway?.write_enabled
 return <div className="sp-gateway">
   <div className="sp-line">
     <strong>吉客云 · {off?'只读':'默认只读'}</strong>
     {off&&<Switch disabled/>}
   </div>
   {reference&&!gateway?.enabled?<p>吉客云保持只读。参考价有效且与 ERP 售价不同时，可发起内部审批。内部审批不会触发回写。</p>:
     gateway?.reason&&<p>{gateway.reason}</p>}
   <p className="sub">保存售价只更新 ERP。回写仅支持整元，须由定价人、申请人以外的财务或管理员审批。管理员逐个开启，滑动确认后自动关闭。</p>
 </div>
}

function Slide({send,close,expiry}){
 const drag=useRef(null)
 const [offset,move]=useState(0),[step,stepTo]=useState(0)
 const [now,tick]=useState(Date.now)
 useEffect(()=>{
   const id=setInterval(()=>tick(Date.now()),1000)
   return ()=>clearInterval(id)
 },[])
 function start(e){
   if(!e.isPrimary||e.button!==0||drag.current)return
   const thumb=e.currentTarget
   const width=thumb.parentElement.clientWidth-thumb.offsetWidth
   if(width<80)return
   stepTo(0)
   thumb.setPointerCapture(e.pointerId)
   drag.current={id:e.pointerId,x:e.clientX,y:e.clientY,width}
 }
 function reset(){drag.current=null;move(0);stepTo(0)}
 function key(e){
   if(drag.current||!['ArrowRight','ArrowLeft','Escape','Enter'].includes(e.key))return
   e.preventDefault()
   if(e.repeat)return
   if(e.key==='Escape')return close()
   if(e.key==='Enter'){
     if(step===4){reset();send()}
     return
   }
   const next=Math.min(4,Math.max(0,step+(e.key==='ArrowRight'?1:-1)))
   const width=e.currentTarget.parentElement.clientWidth-e.currentTarget.offsetWidth
   if(width<80)return
   stepTo(next)
   move(width*next/4)
 }
 function end(e){
   const d=drag.current
   if(!d||d.id!==e.pointerId)return
   reset()
   if(e.clientX-d.x>=d.width-6&&Math.abs(e.clientY-d.y)<48)send()
 }
 function slide(e){
   const d=drag.current
   if(d?.id===e.pointerId)move(Math.min(d.width,Math.max(0,e.clientX-d.x)))
 }
 return <div className="sp-confirm">
   <div className="sp-line"><strong>仅写入本规格 · {Math.max(0,Math.ceil((expiry-now)/1000))} 秒后关闭</strong>
     <Button kind="link" onClick={close}>取消回写</Button></div>
   <div className="sp-track">
     {step===4?'按回车确认回写':'向右滑到底，确认回写'}
     <span style={{transform:'translateX('+offset+'px)'}} role="slider" tabIndex={0}
       aria-label="向右滑动确认回写，键盘分四步向右，滑到底后按回车"
       aria-valuemin={0} aria-valuemax={100} aria-valuenow={step*25}
       onKeyDown={key} onBlur={reset} onPointerDown={start} onPointerMove={slide}
       onPointerUp={end} onPointerCancel={reset} onLostPointerCapture={reset}>→</span>
   </div>
 </div>
}

export default function PriceSync({row,gateway,session,actions,disabled,edit,fresh}){
 const {task,run,retry,close}=actions,s=row.sync,d=row.detail
 const info=useId(),mine=task?.key===row.key?task:null
 if(!s||(!gateway?.enabled&&s.state==='idle'&&!s.internal?.can_review))return null
 const available=edit&&!disabled&&!task?.error
 const live=available&&gateway?.enabled===true&&fresh
 const whole=cents(row.price)&&row.price>0&&row.price%100===0
 const active=!!mine?.expiry
 const valid=whole&&s.price===row.price&&cents(s.original)&&s.original!==s.price
 const writable=live&&gateway.write_enabled&&valid&&s.can_arm===true&&session?.role==='admin'&&s.state==='approved'
 const toggle=()=>active?close():run(row,'arm')
 const busy=!!task?.verb
 const checked=s.state==='verified'&&consistent(s)
 const warn=['blocked','review','stale'].includes(s.state)||s.state==='verified'&&!checked
 return <section className={'sp-sync'+(active?' sp-armed':'')} aria-label={'吉客云调价 '+d.skuBarcode}>
  <div className="sp-line">
   <div className="row"><Tag tone={checked?'green':warn?'amber':'gray'}>{priceStatus(s)}</Tag>
     {s.updated_at&&<small>{s.updated_at}</small>}</div>
   {available&&s.internal?.can_review&&<Button disabled={busy} kind="soft" onClick={()=>run(row,'review')}>发起内部审批</Button>}
   {available&&s.internal?.can_accept&&<Button disabled={busy} kind="primary" onClick={()=>run(row,'accept')}>通过内部审批</Button>}
   {available&&s.internal?.can_cancel&&<Button disabled={busy} onClick={()=>run(row,'cancel')}>{s.requester===session.username?'撤回内部申请':'驳回内部申请'}</Button>}
   {s.state==='approved'&&<Switch info={info} disabled={!active&&(!writable||busy)} on={active} click={toggle}/>}
   {live&&whole&&s.can_request===true&&!priceLocked(s)&&<Button disabled={busy} kind="soft" onClick={()=>run(row,'request')}>发起调价审批</Button>}
  </div>
  {s.state!=='idle'&&<>
   <div className="sp-line">
     <span id={info}><span className="sp-sr">{d.goodsName} · {d.skuName} · 条码 {d.skuBarcode} · </span>吉客云原价 {money(s.original)} → 目标 <strong>{money(s.price)}</strong> / {d.unitName}</span>
     {['review','verified'].includes(s.state)&&cents(s.observed)&&<span>回读 {money(s.observed)} / {d.unitName}</span>}
   </div>
   <div className="sub">{[row.actor&&'定价人 '+row.actor,s.requester&&'申请人 '+s.requester,s.approver&&'审批人 '+s.approver,row.note].filter(Boolean).join(' · ')}</div>
   {s.adjustment_no&&<p>吉客云调价单 {s.adjustment_no}</p>}
   {s.state==='internal_pending'&&!s.message&&<p>请由定价人和申请人以外的财务或管理员核准。24 小时有效，仅记录在 ERP。</p>}
   {s.state==='pending'&&!s.can_approve&&!s.message&&<p>等待另一位财务或管理员审批。</p>}
   {s.state==='approved'&&!writable&&!active&&!mine?.error&&!s.message&&<p>{gateway?.write_enabled?'请由管理员核对原价和单位后开启回写。':'吉客云写入未开放。'}</p>}
  </>}
  {s.message&&s.message!==priceStatus(s)&&<p className={warn?'sp-warning':''}>{s.message}</p>}
  {live&&!whole&&!s.message&&<p className="sp-warning">仅支持整元回写，ERP 保留原价不取整。</p>}
  {available&&!active&&<div className="row">
    {live&&s.state==='pending'&&s.can_approve===true&&valid&&<Button disabled={busy} kind="soft" onClick={()=>run(row,'approve')}>通过审批</Button>}
    {s.can_reject===true&&<Button disabled={busy} onClick={()=>run(row,'reject')}>{session?.username===s.requester?'撤回申请':'驳回申请'}</Button>}
    {live&&s.can_check===true&&<Button disabled={busy} onClick={()=>run(row,'check')}>仅重新回读</Button>}
    {(waiting.includes(s.state)||s.state==='pending')&&<Button kind="link" disabled={busy} onClick={retry}>刷新进度</Button>}
  </div>}
  {mine?.error&&<p className="sd-error" role="alert">{mine.error} <Button kind="link" onClick={retry} disabled={busy}>刷新进度</Button></p>}
  {mine?.info&&<p role="status">{mine.info}</p>}
  {mine?.verb&&!active&&<p role="status">{mine.verb==='send'?'正在提交，请勿重复操作…':'正在核对…'}</p>}
  {active&&writable&&<Slide expiry={mine.expiry} send={()=>run(row,'send')} close={()=>close()}/>}
 </section>
}
