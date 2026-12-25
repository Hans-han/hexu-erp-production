import {useEffect,useRef,useState} from 'react'
import {api,post} from './liveApi.js'

function checked(value){
 if(!Array.isArray(value?.rows)||!Number.isSafeInteger(value.version)||value.version<0)
   throw new Error('本机账套返回的草稿格式错误，请重新打开。')
 return value
}

// Drafts live only in the local acceptance database. Never retry a conflicting
// write with the other tab's version, since that would discard its changes.
export function useLocalBook(book){
 const [data,set]=useState(null)
 const [saving,busy]=useState(false)
 const lock=useRef(false)
 const current=book&&data?.book===book?data:null
 useEffect(()=>{
   if(!book)return
   const abort=new AbortController()
   api('/api/local-book?book='+encodeURIComponent(book),{signal:abort.signal})
    .then(checked)
    .then(({rows,version})=>{if(!abort.signal.aborted)set({book,rows,version})})
    .catch(error=>{if(!abort.signal.aborted)set({book,error})})
   return ()=>abort.abort()
 },[book])
 async function save(rows){
   if(!current||current.error)throw new Error('账套尚未就绪，请刷新后重试。')
   if(lock.current)throw new Error('正在保存上一笔更改。')
   lock.current=true
   busy(true)
   try{
     const result=checked(await post('/api/local-book',{book,version:current.version,rows}))
     set({book,version:result.version,rows:result.rows})
     return result
   }finally{lock.current=false;busy(false)}
 }
 return {rows:current?.rows||[],loading:!!book&&!current,error:current?.error,saving,save}
}
