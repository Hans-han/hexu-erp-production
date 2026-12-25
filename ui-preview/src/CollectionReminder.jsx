import React,{useEffect} from 'react'
import {Button} from './ui.jsx'
import {hasModule,restrictedPreview} from './moduleAccess.js'
import {useRead} from './liveApi.js'

// Server time is authoritative. Re-read at the next minute boundary without
// resetting in-flight receipt forms, and let the normal cycle handle sleep.
export function useReminderClock(seconds,retry,paused=false){
  useEffect(()=>{
    if(paused||!Number.isSafeInteger(seconds)||seconds<1||seconds>60)return
    const timer=setTimeout(()=>{
      if(!document.hidden&&navigator.onLine!==false)retry()
    },seconds*1000)
    return ()=>clearTimeout(timer)
  },[seconds,retry,paused])
}

export default function CollectionReminder({session,openDesk}){
  const allowed=hasModule(session,'collection')&&!restrictedPreview(session)&&
    session.desk_access?.includes('/api/collection-desk')&&['operations','editor','admin','finance','sales'].includes(session.role)
  const {data,retry,stale}=useRead(allowed?'/api/collection-desk?view=reminders':'',{auto:true})
  useReminderClock(data?.seconds_to_next,retry,!allowed)
  useEffect(()=>{
    if(!allowed)return
    window.addEventListener('hexu:receivables',retry)
    return ()=>window.removeEventListener('hexu:receivables',retry)
  },[allowed,retry])
  if(!allowed||stale||!Number.isSafeInteger(data?.due)||data.due<1)return null
  return <aside className="live-warn between" role="status">
    <strong>{data.due} 笔应收已到跟进时间</strong>
    <Button kind="link" onClick={()=>openDesk('collection-desk',{initial:'follow'})}>查看跟进提醒</Button>
  </aside>
}
