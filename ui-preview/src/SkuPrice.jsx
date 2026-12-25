import React,{useRef,useState,useEffect} from 'react'
import {Button,Tag,money} from './ui.jsx'
import {api} from './liveApi.js'
import {csvCell} from './invoiceRows.js'
import PriceSync,{SyncInfo,priceLocked,priceStatus,usePriceSync} from './PriceSync.jsx'
import './sku-price.css'

const status='仅 ERP · 未同步吉客云'
const yuan=n=>Number.isSafeInteger(n)?(n/100).toFixed(2):''
function parsePrice(text){
 const v=text.trim()
 if(!/^\d{1,12}(\.\d{1,2})?$/.test(v))return null
 const [whole,part='']=v.split('.')
 const n=Number(whole)*100+Number(part.padEnd(2,'0'))
 return n>0&&n<=10**13?n:null
}

function download(rows,end){
 const fields=['货主 ID','货主名称','SKU ID','货号','条码','商品','规格','容量','吉客云原单位','ERP 计价单位',
   '调整前（元）','统一零售价（元）','调价人','日期','调价依据','库存快照时间','同步状态']
 const records=rows.map(r=>{
   const d=r.detail
   return [d.ownerId,d.ownerName,d.skuId,d.goodsNo,d.skuBarcode,d.goodsName,d.skuName,d.displaySpec,
     d.unitName,d.displayUnit||d.unitName,yuan(r.old_price),yuan(r.price),r.actor,r.day,r.note,end,r.sync?.state&&r.sync.state!=='idle'?priceStatus(r.sync):status]
 })
 const csv=[fields,...records].map(row=>row.map(csvCell).join(',')).join('\r\n')
 const a=document.createElement('a')
 a.href=URL.createObjectURL(new Blob(['\ufeff',csv],{type:'text/csv;charset=utf-8'}))
 a.download='ERP统一零售价核对清单-'+end.slice(0,10)+'.csv'
 a.click()
 setTimeout(()=>URL.revokeObjectURL(a.href),1000)
}

function ReferenceSummary({source}){
 const state={ready:'只读参考',stale:'已过期',error:'读取失败',unavailable:'暂不可用'}[source.state]||'暂不可用'
 return <div className="sp-reference sp-line">
   <span>吉客云零售价 · {state}{['ready','stale'].includes(source.state)&&' · 已匹配 '+source.matched+' / '+source.total+' 个规格'}</span>
   <small>{source.observed_at?'采集于 '+source.observed_at:'暂无采集时间'}</small>
 </div>
}

function ComparePrice({row:r,source,fresh}){
 const d=r.detail,unit=d.displayUnit||d.unitName
 const readable=['ready','stale'].includes(source.state)
 const known=readable&&!r.remote_issue&&Number.isSafeInteger(r.remote_price)&&r.remote_price>=0
 const local=Number.isSafeInteger(r.price)&&r.price>0
 const hold=!readable?(source.state==='error'?'参考价读取失败':'参考价暂不可用'):
   r.remote_issue||(!known?'未匹配参考价':source.state==='stale'?'参考价已过期':
    !source.observed_at?'采集时间未知':!fresh?'库存资料已过期':
    !d.unitName||unit!==d.unitName?'计价单位需核对':r.issue||r.changed?'规格需核对':'')
 const gap=local&&known&&!hold?r.price-r.remote_price:null
 return <div className="sp-comparison">
   <div><small>吉客云参考价</small><b>{known?money(r.remote_price):'—'} / {d.unitName||'单位未知'}</b></div>
   <div><small>ERP 定价</small><strong>{local?money(r.price)+' / '+(unit||'单位未知'):'未设置'}</strong></div>
   {hold?<span className="sp-warning">{hold}，暂不比价</span>:
    gap!==null&&<span className={gap?'sp-warning':''}>{gap?'ERP '+(gap>0?'高 ':'低 ')+money(Math.abs(gap)):'价格一致'}</span>}
 </div>
}

function Editor({row,save,cancel}){
 const [value,setValue]=useState(yuan(row.price)),[note,setNote]=useState('')
 const cents=parsePrice(value),same=cents===row.price
 const ready=!!cents&&!same&&!!note.trim()
 const unit=row.detail.displayUnit||row.detail.unitName
 return <form className="sd-grid sp-edit" onSubmit={e=>{
   e.preventDefault()
   if(ready)save('retail',()=>({key:row.key,price:cents,note:note.trim()}))
 }}>
   <label>统一零售价（元）<input autoFocus required inputMode="decimal" value={value}
     maxLength={15} placeholder="输入单位售价" onChange={e=>setValue(e.target.value)}/></label>
   <label>调价依据<input required maxLength={200} value={note} placeholder="如价目表版本或审批单号" onChange={e=>setNote(e.target.value)}/></label>
   {!!cents&&cents%100!==0&&<small className="sd-wide">ERP 可保留分。吉客云仅可申请整元回写，不自动取整。</small>}
   <div className="sd-wide sp-line">
    <span aria-live="polite">{!cents?'请输入大于零的金额，最多两位小数':same?'请填写调整后的价格':
       (row.price?money(row.price):'未设置')+' → '+money(cents)+' / '+unit}</span>
    <div className="sp-line">
     <Button onClick={cancel}>取消</Button>
     <Button type="submit" kind="primary" disabled={!ready}>保存统一售价</Button>
    </div>
   </div>
 </form>
}

export default function SkuPrice({data,save,query,search,edit,session,retry,onPause}){
 const {source,rows,offset,total,priced,blocked,limit,upstream}=data
 const actions=usePriceSync(data.version,retry)
 const [q,setQ]=useState(query.q),[chosen,select]=useState('')
 const [busy,setBusy]=useState(false),[error,fail]=useState('')
 const unavailable=!!actions.task?.verb||busy
 const mounted=useRef(true)
 useEffect(()=>{mounted.current=true;return ()=>{mounted.current=false}},[])
 const fresh=source.state==='ready'
 const changed=q.trim()!==query.q
 const paused=!!(unavailable||chosen||changed||actions.task?.error)
 React.useLayoutEffect(()=>{
   onPause?.(paused)
   return ()=>onPause?.(false)
 },[onPause,paused])
 async function exportPrices(){
   if(unavailable||!priced||!fresh||changed)return
   fail('');setBusy(true)
   try{
     const current=await api('/api/sales-desk?'+new URLSearchParams({view:'retail',q:query.q,export:'1'}))
     if(!mounted.current)return
     if(!current.rights?.finance||current.version!==data.version||current.revision!==data.revision||
        current.source.state!=='ready'||current.rows.length!==priced||
        current.rows.some(r=>!Number.isSafeInteger(r.price)||r.price<=0||r.issue))
       throw Error('售价或库存资料已变化，请核对最新记录后再导出。')
     download(current.rows,current.source.end)
   }catch(e){if(mounted.current)fail(e.message)}
   finally{if(mounted.current)setBusy(false)}
 }
 if(!data.rights?.finance)return null
 return <section className="sd-section sp-prices">
   <div className="sp-line"><strong>统一零售价</strong>
     {!data.price_gateway?.enabled&&!rows.some(r=>r.sync?.internal)&&<Tag>{upstream?'ERP 独立定价':status}</Tag>}</div>
   <div className="sub">同一货主的同一规格跨仓共用售价。客户活动价、供货价、对下价及历史订单实付均保持原值。</div>
   <SyncInfo gateway={data.price_gateway} reference={!!upstream}/>
   {source.error&&<div className="sd-error" role="alert">{source.error}</div>}
   {source.end&&<>
    <div className="sub">{source.owner} · 库存截至 {source.end}</div>
    <form className="sp-line sp-search" onSubmit={e=>{e.preventDefault();search({q:q.trim(),offset:0})}}>
     <input aria-label="搜索统一售价" type="search" placeholder="搜索品名、规格、货号、条码或 SKU ID" value={q} disabled={unavailable}
       onChange={e=>setQ(e.target.value)} maxLength={120}/>
     <Button kind="primary" type="submit" disabled={unavailable}>查询</Button>
     {query.q&&<Button disabled={unavailable} onClick={()=>{setQ('');search({q:'',offset:0})}}>清空</Button>}
    </form>
    {changed?<div className="sd-hint">条件已修改，请点击查询。</div>:<>
     <div className="sp-line">
       <span>共 {total} 个规格 · 已定价 {priced}{blocked?' · 待核资料 '+blocked:''}</span>
       <Button kind="soft" disabled={!fresh||!priced||unavailable} onClick={exportPrices}
         title="导出当前查询全部已定价规格">{busy?'核对中…':'导出核对清单'}</Button>
     </div>
     {upstream&&<ReferenceSummary source={upstream}/>}
     {error&&<div className="sd-error" role="alert">{error}</div>}
     {!rows.length&&<div className="sd-hint">{total?'本页无结果，请返回上一页。':'未找到规格，可改用货号或条码查询。'}</div>}
     {rows.map(r=>{
       const d=r.detail
       return <article className="sp-item" key={r.key}>
        <div className="sp-line">
         <div className="sp-name">
          <strong>{d.goodsName||'缺品名'}</strong> {d.skuName} {d.displaySpec}
          <div className="sub">货号 {d.goodsNo||'—'} · 条码 {d.skuBarcode||'—'} · {r.warehouses} 仓</div>
          <div className="sub">SKU {d.skuId} · 计价单位 {d.displayUnit||d.unitName||'—'}{d.displayUnit&&'（吉客云原单位 '+d.unitName+'）'}</div>
         </div>
         <div className="sp-line">
          {!upstream&&<strong>{r.price?money(r.price)+' / '+(d.displayUnit||d.unitName):'未设置'}</strong>}
          {edit&&fresh&&!r.issue&&!priceLocked(r.sync)&&chosen!==r.key&&
           <Button disabled={unavailable||!!actions.task?.error} kind="soft" onClick={()=>select(r.key)}>{r.price?'修改售价':'设置售价'}</Button>}
         </div>
        </div>
        {upstream&&<ComparePrice row={r} source={upstream} fresh={fresh}/>}
        {(r.issue||r.changed)&&<div className="sd-error">{r.issue||'规格资料已变化，原售价未沿用。请核实后重新定价。'}</div>}
        {(r.price||priceLocked(r.sync))&&chosen!==r.key&&<PriceSync row={r} gateway={data.price_gateway}
         {...{session,actions,edit}} fresh={fresh&&!r.issue} disabled={busy||!!chosen}/>}
        {!!r.history.length&&<details>
         <summary>调价记录 · {r.history[0].day} · {r.history[0].actor}</summary>
         <div className="sub">最近 6 次调整</div>
         {r.history.map((h,i)=><div className="sp-log" key={i}>
          <strong>{h.old_price?money(h.old_price):'未设置'} → {money(h.price)}</strong>
          {h.signature!==r.key&&'（历史规格）'} · {h.day} · {h.actor} · {h.note}
         </div>)}
        </details>}
        {chosen===r.key&&edit&&fresh&&!r.issue&&<Editor row={r} save={save} cancel={()=>select('')}/>}
       </article>
     })}
     {(total>limit||offset>0)&&<div className="sp-line">
      <Button disabled={unavailable||!offset} onClick={()=>search({q:query.q,offset:Math.max(0,offset-limit)})}>上一页</Button>
      <span>第 {Math.floor(offset/limit)+1} 页</span>
      <Button disabled={unavailable||offset+limit>=total} onClick={()=>search({q:query.q,offset:offset+limit})}>下一页</Button>
     </div>}
    </>}
   </>}
 </section>
}
