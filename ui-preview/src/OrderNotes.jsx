import React,{useState,useRef} from 'react'
import {useRead,post} from './liveApi.js'
import {Button} from './ui.jsx'
import './orderNotes.css'

const path='/api/sales-desk'

export default function OrderNotes({row,canWrite,expanded=false}){
  const [open,toggle]=useState(expanded)
  const [history,paginate]=useState([])
  const [body,edit]=useState('')
  const [busy,wait]=useState(false)
  const [error,fail]=useState('')
  const request=useRef(null)
  const before=history.at(-1)
  const url=path+'?'+new URLSearchParams({view:'order_notes',line_id:row.line_id,...(before?{before}:{})})
  const {data,loading,error:readError,retry}=useRead(open?url:'')
  async function submit(e){
    e.preventDefault()
    if(busy||!body.trim()||data?.order_no!==row.order_no)return
    wait(true);fail('')
    try{
      if(!request.current)request.current=Array.from(crypto.getRandomValues(new Uint32Array(4)),n=>n.toString(16).padStart(8,'0')).join('')
      const result=await post(path,{action:'order_note',line_id:row.line_id,order_no:row.order_no,note:body.trim(),request_id:request.current})
      if(!result?.ok)throw Error('请刷新核对备注是否已保存')
      request.current=null;edit('');paginate([]);retry()
    }catch(err){fail(err.message)}finally{wait(false)}
  }
  return <details className="order-notes" open={open} onToggle={e=>toggle(e.currentTarget.open)}>
    <summary>订单备注{data?.total?' · '+data.total+' 条':''}</summary>
    <p className="sub">同一订单的商品行共享此记录。仅内部可见，不修改原单或财务金额。</p>
    {loading?<p role="status">读取备注中…</p>:readError||!data||data.order_no!==row.order_no?
      <p role="alert">{readError||'请核对备注所属订单'} <Button onClick={retry}>重试</Button></p>:<>
      {canWrite&&<form onSubmit={submit}>
        <textarea aria-label="新增订单备注" value={body} maxLength={600} rows={3} disabled={busy}
          placeholder="记录客户要求、发货约定或需要同事跟进的事项" onChange={e=>{edit(e.target.value);request.current=null;fail('')}}/>
        <div className="between"><small>{body.length} / 600</small>
          <Button type="submit" kind="primary" disabled={busy||!body.trim()}>{busy?'保存中…':'添加备注'}</Button></div>
      </form>}
      {error&&<p role="alert" className="sd-error">{error}</p>}
      <div className="between"><strong>历史记录 · {data.total} 条</strong><Button kind="link" onClick={retry}>刷新备注</Button></div>
      {!data.rows.length&&<p className="sub">这张订单还没有备注。</p>}
      {data.rows.map(r=><article key={r.id}><div className="between"><b>{r.actor}</b><time>{r.created}</time></div><p>{r.note}</p></article>)}
      <div className="row">{before&&<Button onClick={()=>paginate(history.slice(0,-1))}>上一页</Button>}
        {data.next_before&&<Button onClick={()=>paginate([...history,data.next_before])}>更早记录</Button>}</div>
    </>}
  </details>
}
