import React from 'react'
import {Button} from './ui.jsx'
import {useRead} from './liveApi.js'
import {salesHandoff} from './salesHandoff.js'

export default function SalesHandoff({data,row,finance,sales,canWrite,canCollect,run,busy,refresh}){
 const url='/api/sales-desk?'+new URLSearchParams({view:'invoice_meta',ids:JSON.stringify([row.line_id])})
 const meta=useRead(url,{revision:data.version})
 const lines=meta.data&&Array.isArray(meta.data.items)&&Array.isArray(meta.data.unpriced)?[...meta.data.items,...meta.data.unpriced]:[]
 const item=lines.find(candidate=>candidate.line_id===row.line_id)
 const state=item&&meta.data.version===data.version&&!meta.stale?
    salesHandoff({item,line:data.line,row,finance,sales,financeWrite:finance&&canWrite,canCollect,
      pendingAdjustment:data.pending_adjustment}):null
 return <section className="sd-section sd-handoff" aria-label="本单财务交接">
  <h3>本单财务交接</h3>
  <p className="sub">按当前商品行显示。开票与应收各自推进，不互相代替。</p>
  {!state?(meta.loading?<p role="status">正在核对本行交接进度…</p>:
   <p role="status">暂无法确认最新交接进度。 <Button kind="link" onClick={()=>{refresh();meta.retry()}}>重新核对</Button></p>):
   <div className="sd-handoff-grid">
    {[['开票与交接',state.invoice],['应收与回款',state.cash]].map(([title,step])=><article key={title}>
     <h4>{title} · {step.state}</h4>
     <p><strong>接手：</strong>{step.owner||'本环节无需接手'}</p>
     <p>{step.reason}</p>
     {step.action&&<Button kind="soft" disabled={busy} onClick={()=>run(step.action.target,state.bill)}>{step.action.label}</Button>}
    </article>)}
   </div>}
 </section>
}
