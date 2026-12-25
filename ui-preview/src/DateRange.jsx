import React,{useId,useRef,useState} from 'react'
import {createPortal} from 'react-dom'
import {allowedDay,calendar,initialMonths,shiftMonth} from './dateRange.js'
import './dateRange.css'

const todayISO=()=>new Intl.DateTimeFormat('sv-SE',{timeZone:'Asia/Shanghai'}).format(new Date())
export default function DateRange({label='日期范围',start='',end='',max='',disabled=false,allowClear=true,onApply}){
 const [open,setOpen]=useState(false),[draft,setDraft]=useState(['','']),[months,setMonths]=useState([])
 const trigger=useRef(null),panel=useRef(null),id=useId()
 const close=()=>{setOpen(false);trigger.current?.focus()}
 function show(){
  if(open)return close()
  setDraft([start,end]);setMonths(initialMonths(start,end,max||todayISO()));setOpen(true)
  requestAnimationFrame(()=>panel.current?.focus())
 }
 function select(i,d){setDraft(prev=>prev.map((v,j)=>i===j?d:v))}
 function jump(i,delta){setMonths(prev=>prev.map((v,j)=>i===j?shiftMonth(v,delta):v))}
 const complete=draft[0]&&draft[1]&&draft[0]<=draft[1]
 return <div className="he-date-range" onKeyDown={e=>{if(open&&e.key==='Escape'){e.preventDefault();e.stopPropagation();close()}}}>
  <button type="button" className="he-date-trigger" ref={trigger} disabled={disabled} aria-expanded={open} aria-controls={id} onClick={show}>
   <span>{label}</span><span className="he-date-value">{start||end?(start||'不限')+' 至 '+(end||'不限'):'选择日期范围'}</span>
  </button>
  {open&&!disabled&&createPortal(<div className="he-date-backdrop" onClick={e=>{if(e.target===e.currentTarget)close()}}><div className="he-date-pop" id={id} role="dialog" aria-modal="true" aria-label={label} ref={panel} tabIndex={-1}
   onKeyDown={e=>{
    if(e.key!=='Tab')return
    const buttons=[...panel.current.querySelectorAll('button:not(:disabled)')]
    if(!buttons.length)return
    if((e.shiftKey&&(document.activeElement===buttons[0]||document.activeElement===panel.current))||
      (!e.shiftKey&&document.activeElement===buttons.at(-1))){
      e.preventDefault();(e.shiftKey?buttons.at(-1):buttons[0]).focus()
    }
   }}>
   <div className="he-date-months">{months.map((month,i)=>{
    const kind=i===0?'start':'end', caption=i===0?'开始日期':'结束日期'
    return <section key={kind} aria-label={caption}><strong>{caption}</strong>
     <div className="he-date-nav">
      <button type="button" aria-label={caption+'上一月'} onClick={()=>jump(i,-1)}>‹</button>
      <span aria-live="polite">{month.slice(0,4)}年{Number(month.slice(5))}月</span>
      <button type="button" aria-label={caption+'下一月'} onClick={()=>jump(i,1)}>›</button>
     </div>
     <div className="he-date-grid">
      {['一','二','三','四','五','六','日'].map(v=><span key={v}>{v}</span>)}
      {calendar(month).map((day,j)=>day?<button key={day} type="button" aria-label={caption+' '+day}
       aria-pressed={day===draft[i]} disabled={!allowedDay(day,kind,...draft,max)}
       className={draft[0]&&draft[1]&&day>=draft[0]&&day<=draft[1]?'he-date-within':''}
       onClick={()=>select(i,day)}>{Number(day.slice(-2))}</button>:<span key={'pad'+j}/>)}
     </div>
    </section>
   })}</div>
   <p aria-live="polite">{draft[0]||'未选开始'} 至 {draft[1]||'未选结束'}</p>
   <div className="he-date-actions">
    {allowClear&&<button type="button" onClick={()=>{setDraft(['','']);setMonths(initialMonths('','',max||todayISO()))}}>清空</button>}
    <button type="button" onClick={close}>取消</button>
    <button type="button" disabled={!complete&&!(allowClear&&!draft[0]&&!draft[1])} onClick={()=>{onApply(...draft);close()}}>应用</button>
   </div>
  </div></div>,document.body)}
 </div>
}
