import React,{useEffect,useRef,useState} from 'react'
import {api,post} from './liveApi.js'
import {orderInvoiceEntry,invoiceStages,invoiceNeeds} from './SalesInvoiceStatus.jsx'
import InvoiceRequest from './InvoiceRequest.jsx'
import './agentBrand.css'

const SalesDesk=React.lazy(()=>import('./SalesDesk.jsx'))
const id=e=>e.source.line_id
const size=50
function project({source,item}){
 const e=orderInvoiceEntry(source,item)
 const done=['pending','ready','handoff','issued'].includes(e.stage)
 const voided=['5010','5020','5030','4122'].includes(e.row.status)
 const cancelling=e.row.status==='4121'
 const active=!voided&&!done&&e.need!=='none'
 const needed=active&&['normal','special'].includes(e.need)
 const ready=!source.nameAlert&&!cancelling&&needed&&e.eligible&&!item?.need_lock
 const reason=voided?'已关闭':done||e.need==='none'?invoiceStages[e.stage]?.[0]:
  cancelling?'取消中':source.nameAlert?'品牌待核对':ready?'可申请':!item||item.need_lock?'需复查':item.hold?String(item.hold):!e.priced?'待核价':
  !needed?'确认票种':e.row.status!=='9090'?'订单未完成':!item.titles.length||e.needsTax?'补全抬头':'核对金额'
 return {...e,needed,ready,reason,check:active&&!ready,price:active&&!cancelling&&item?.status==='unpriced'&&!item.need_lock}
}
const labels={'@alerts':'品牌与品名待核对','@quotes':'报价待核对','@tasks':'核价转办','@exceptions':'档案差异'}
const groupKey=s=>JSON.stringify([s.sku,s.goods_name,s.spec])
const filters={'全部':()=>true,'需核对':e=>e.check,'需开票':e=>e.needed,'可申请':e=>e.ready}
export default function AgentBrand({session,text,close,sourceReport}){
 const read=brand=>post('/api/agent/chat',sourceReport?{batch:'report',ref:sourceReport.ref,proof:sourceReport.card.proof}:{batch:'brand',brand})
 const [data,set]=useState(null),[error,fail]=useState(''),[busy,wait]=useState(true)
 const [filter,change]=useState(sourceReport?'全部':/核对|检验/.test(text)?'需核对':/开票/.test(text)?'需开票':'全部')
 const [ids,pick]=useState([]),[page,move]=useState(0),[review,inspect]=useState(false),[form,open]=useState(null)
 const [query,type]=useState(''),[status,narrow]=useState(''),[message,notify]=useState(''),[group,pin]=useState('')
 const list=useRef(null)
 const rows=React.useMemo(()=>data?.lines.map(project)||[],[data])
 const groups=React.useMemo(()=>{
  const m=new Map()
  if(data?.brand==='@exceptions')for(const {source:s} of rows){
   const k=groupKey(s)
   if(!m.has(k))m.set(k,{title:[s.sku||'无货号',s.goods_name,s.spec].filter(Boolean).join(' · '),n:0})
   m.get(k).n++
  }
  return [...m].sort((a,b)=>b[1].n-a[1].n)
 },[rows])
 const inStatus=e=>(!group||groupKey(e.source)===group)&&(!status||status==='待核价'&&e.price||status==='已完成'&&e.row.status==='9090'||e.source.status_name===status)
 const subset=rows.filter(inStatus)
 const visible=subset.filter(filters[filter]), selected=rows.filter(e=>ids.includes(id(e)))
 const brandCount=data?.brands.reduce((n,x)=>n+x[1],0)||0
 const total=brandCount+(data?.missing||0)
 function follow(e){
  e.preventDefault()
  const cmd=query.trim().replace(/^(把|从)?(刚才)?(这批|那批|其中|里面|的|中|订单|只看|筛选|挑出|帮我|给我|显示|只要|再|选出|保留|把|查|看|我要|仅|一下| )+/g,'').replace(/(的|订单|商品|挑出来|筛出来|明细|出来|吧|。|一下| |了)+$/g,'')
  const next=['已完成','待核价','发货在途','待审核','审核中','全部'].find(x=>x===cmd)
  if(!next){notify('支持「只看已完成」「待核价」「发货在途」「审核中」「待审核」「全部」。当前选择已保留。');return}
  const applies=x=>next==='全部'||next==='已完成'&&x.row.status==='9090'||next==='待核价'&&x.price||x.source.status_name===next
  if(ids.length){
   const kept=selected.filter(applies).map(id)
   if(!kept.length){notify('已选批次中没有符合条件的行，保留原选择。');return}
   pick(kept);inspect(true);notify('已从 '+ids.length+' 行中筛出 '+kept.length+' 行')
  }else{narrow(next==='全部'?'':next);move(0);notify('')}
  type('')
 }
 function transfer(batch){
  run(async()=>{
   const {fresh}=await recheck(ids)
   if(!list.current)return
   const saved=await post('/api/agent/chat',{batch,ids,version:fresh.version,observed:fresh.observed})
   notify((batch==='handoff'?'已转给管理员核价 ':'已结束转办 ')+saved.count+' 行')
   reset();set(await read(data.brand))
  })
 }
 const slice=visible.slice(page*size,(page+1)*size)
 const additions=slice.map(id).filter(k=>!ids.includes(k)).slice(0,size-ids.length)
 const allReady=!['@exceptions','@quotes'].includes(data?.brand)&&selected.length>0&&selected.every(e=>e.ready)
 const canPrice=!selected.some(e=>e.source.nameAlert)&&session.role==='admin'&&session.desk_writes?.includes('/api/sales-desk')&&selected.length>0&&selected.every(e=>e.price)
 function reset(){pick([]);inspect(false);move(0)}
 async function run(fn){
  wait(true);fail('')
  try{await fn()}catch(e){
   if([401,403].includes(e.status)||(sourceReport&&e.status===409)){
    set(null);reset();open(null);notify('');type('');pin('');narrow('')
   }
   fail(e.message)
  }finally{wait(false)}
 }
 function load(brand='',keep=false){
  run(async()=>{
   const next=await read(brand)
   if(!keep){reset();narrow('');type('');pin('');notify('');if(labels[brand])change('全部')}
   else{
    const valid=new Set(next.lines.map(project).filter(inStatus).filter(filters[filter]).map(id))
    const kept=ids.filter(k=>valid.has(k))
    pick(kept)
    if(!kept.length)inspect(false)
    if(kept.length!==ids.length)fail('订单状态已更新，已移出不符合当前条件的明细。')
    if(page*size>=valid.size)move(0)
   }
   set(next)
  })
 }
 useEffect(()=>{
  let active=true
  run(async()=>{
   const first=await read('')
   if(sourceReport){if(active)set(first);return}
   const names=first.brands.filter(([name])=>text.toLowerCase().includes(name.toLowerCase()))
   const next=/档案差异|品牌异常/.test(text)?await read('@exceptions'):/核价转办/.test(text)?await read('@tasks'):/报价待核对/.test(text)&&session.role==='admin'?await read('@quotes'):names.length===1&&!/昨天|今天|昨日|本月|上月|最近|客户|平台|日期|金额|无需|不需要|不含|排除|除了|专票|普票|单号/.test(text)?await read(names[0][0]):first
   if(active){set(next);if(labels[next.brand])change('全部');if(next.brand&&text.includes('已完成'))narrow('已完成')}
  })
  return ()=>{active=false}
 },[])
 useEffect(()=>{if(list.current)list.current.scrollTop=0},[page,review,filter,data?.brand])
 async function recheck(chosen){
  const fresh=await read(data.brand)
  const current=new Map(fresh.lines.map(r=>[r.source.line_id,r]))
  const previous=new Map(data.lines.map(r=>[r.source.line_id,r]))
  if(fresh.brand!==data.brand||fresh.version!==data.version||fresh.observed!==data.observed||
   chosen.some(k=>!current.has(k)||!previous.has(k)||JSON.stringify(current.get(k))!==JSON.stringify(previous.get(k)))){
   set(fresh);reset();notify('');throw Error('明细或账套版本有变化，请重新勾选核对。')
  }
  return {fresh,current}
 }
 function handoff(kind,row){
  run(async()=>{
   const {fresh,current}=await recheck(row?[id(row)]:ids)
   if(kind==='request'){
    const meta=await api('/api/sales-desk?'+new URLSearchParams({view:'invoice_meta',ids:JSON.stringify(ids)}))
    const items=ids.map(k=>meta.items.find(r=>r.line_id===k))
    if(!allReady||meta.version!==fresh.version||items.some((item,i)=>!item||!project({...current.get(ids[i]),item}).ready))
     throw Error('开票条件已变化，请刷新批次后核对。')
    open({items,version:meta.version})
   }else if(row)open({order:row.source,initial:'sale'})
   else if(canPrice)open({initial:'batch',batchScope:{recheck_ids:JSON.stringify(ids)}})
  })
 }
 function back(){open(null);load(data.brand,true)}
 return <section className="ab" aria-label="品牌订单批次">
  <header><button onClick={close}>← 对话</button><strong>{review?'核对已选明细':sourceReport?'处理所示订单':'按品牌处理订单'}</strong>
   {data?.brand&&!sourceReport&&<button disabled={busy} onClick={()=>load()}>换品牌</button>}</header>
  {data&&(sourceReport?<small>报表中显示的 {sourceReport.card.rows.length} 行 · {sourceReport.card.source}</small>:text&&<small>仅按品牌与下方状态筛选 · {text.slice(0,64)}</small>)}
  {busy&&<small role="status">正在核对吉客云快照与开票状态…</small>}
  {error&&<div role="alert">{error} {sourceReport&&!data
   ?<button disabled={busy} onClick={close}>返回对话重新查询</button>
   :<button disabled={busy} onClick={()=>load(data?.brand)}>刷新批次</button>}</div>}
  {data&&!data.brand&&<>
   <div className="ab-stats"><div>品牌已归集<strong>{total?(brandCount*100/total).toFixed(2)+'%':'—'}</strong></div>
    <button disabled={busy||!data.missing} onClick={()=>load('@exceptions')}>档案差异<strong>{data.groups} 组</strong>{data.missing} 行</button>
    <button disabled={busy||!data.todo} onClick={()=>load('@tasks')}>核价转办<strong>{data.todo} 行</strong>{session.role==='sales'?'跟进':'待处理'}</button></div>
   {data.alerted>0&&<button className="ab-quote" disabled={busy} onClick={()=>load('@alerts')}><strong>品牌与品名待核对 · {data.alerted} 行 →</strong><small>已归集行中含其他品牌词，原始档案保留</small></button>}
   {data.quoteCount!==undefined&&<button className="ab-quote" disabled={busy||!data.quoteCount} onClick={()=>load('@quotes')}><strong>客户报价 · {data.quoteCount} 行待核对</strong><small>{data.quoteSheets} 张报价单 · 同商品有效期内 {data.quoteCoverage} 行 · 已核对客户编码 {data.quoteChecks} 行</small><small>{data.referenceCount} 行可查商品参考价 · {data.priceDate}</small></button>}
   <b>选择品牌 · {data.brands.length}</b>
   <small>{session.role==='sales'?'本人或共享池授权订单':'全部授权订单'} · 按商品行统计</small>
   <div className="ab-list">{data.brands.map(([name,n])=><button className="ab-choice" disabled={busy} key={name} onClick={()=>load(name)}>{name}<span>{n} 行 →</span></button>)}</div>
   <small>{data.brands.length?'':'暂无可选品牌。'}原单快照 {data.observed} · 品牌归集不代表核价完成</small>
  </>}
  {data?.brand&&<>
   <div><b>{sourceReport?'当前报表明细':labels[data.brand]||data.brand}</b> · {new Set(rows.map(e=>e.source.order_no)).size} 单 / {rows.length} 行</div>
   {message&&<small role="status">{message}</small>}
   {!review&&groups.length>0&&<select aria-label="档案差异分组" value={group} onChange={e=>{pin(e.target.value);reset()}}><option value="">全部差异 · 按货号、品名和规格分组</option>{groups.map(([k,v])=><option key={k} value={k}>{v.n} 行 · {v.title}</option>)}</select>}
   <form className="ab-follow" onSubmit={follow}><input aria-label="追问当前批次" value={query} onChange={e=>type(e.target.value)} placeholder={ids.length?'从已选中筛，例如「只看已完成」':'继续筛选，例如「只看待核价」'}/><button disabled={busy||!query.trim()}>筛选</button>{status&&<button type="button" onClick={()=>{narrow('');reset()}}>{status} ×</button>}</form>
   {!review&&<nav>{Object.entries(filters).map(([label,f])=><button key={label} aria-pressed={label===filter} disabled={busy} onClick={()=>{if(filter!==label){reset();change(label)}}}>{label} {subset.filter(f).length}</button>)}</nav>}
   {!review&&<header>
    <button disabled={busy||!additions.length} onClick={()=>pick([...ids,...additions])}>{ids.length?'追加':'选本页'} {additions.length} 行</button>
    {visible.length>size&&<><button disabled={busy||!page} onClick={()=>move(page-1)}>上页</button>{page+1} / {Math.ceil(visible.length/size)}<button disabled={busy||(page+1)*size>=visible.length} onClick={()=>move(page+1)}>下页</button></>}
   </header>}
   <div className="ab-list" ref={list}>
    {!review&&!slice.length&&<p>{filter==='需开票'?'没有已确认普票或专票的待申请明细。需求待确认的订单可在「需核对」中查看。':'当前条件下没有明细。'}</p>}
    {(review?selected:slice).map(e=>{
     const s=e.source,k=id(e),checked=ids.includes(k)
     return <article key={k} className={checked?'ab-on':''}>
      <label>
       {!review&&<input type="checkbox" checked={checked} disabled={busy||(!checked&&ids.length>=size)} onChange={()=>pick(checked?ids.filter(x=>x!==k):[...ids,k])}/>}
       <div><strong>{s.goods_name||s.sku}</strong>
        {s.nameAlert&&<small>档案品牌 {s.nameAlert}</small>}
        {s.exception&&<small>{s.exception} · {s.sku||'无货号'} · {s.spec}</small>}
        <small>{s.order_no} · {s.status_name||s.status} · {s.qty} 件</small>
        {review&&<><small>网店单号 {s.web_order_no||'未提供'}</small><small>SKU {s.sku||'未提供'} · {s.ordered_at}</small></>}
        <small><em className={e.ready?'ok':''}>{e.reason}</em> {invoiceNeeds[e.need]} {s.transferred&&' · 已转办'}</small>
       </div>
       <div><b>{Number.isSafeInteger(s.sale_cents)?'¥'+(s.sale_cents/100).toFixed(2):'—'}</b><small>原单金额</small></div>
      </label>
      {s.offers?.map((v,i)=><div className="ab-compare" key={i}>原单单价 {s.orderPrice==null?'未提供':(s.orderPrice/100).toFixed(2)}　报价 {v.number} · {v.amount} / {v.unit||'单位未提供'}<small>{v.reason} · {v.same===false?'数值不同':v.same?'数值一致，待核口径':'需确认计价口径'}，未改价</small></div>)}
      {review&&s.prices&&<small>参考 · {Object.entries(s.prices).map(([k,v])=>k+' ¥'+v).join('　')} / {s.priceUnit}（非客户报价）</small>}
      {review&&<button disabled={busy} onClick={()=>handoff('order',e)}>查看销售单 →</button>}
     </article>
    })}
   </div>
   <footer><header><b>已选 {ids.length} / 50 行</b>{review?<button disabled={busy} onClick={()=>inspect(false)}>修改选择</button>:<button disabled={busy||!ids.length} onClick={()=>pick([])}>清空</button>}</header>
    <header>
     {!review&&<button className="ab-next" disabled={busy||!ids.length} onClick={()=>inspect(true)}>核对这批</button>}
     {session.role==='sales'&&selected.length>0&&selected.every(e=>e.price&&!e.source.transferred)&&<button className="ab-next" disabled={busy} onClick={()=>transfer('handoff')}>转管理员核价</button>}
     {session.role==='admin'&&selected.length>0&&selected.every(e=>e.source.transferred)&&<button disabled={busy} onClick={()=>transfer('resolve')}>结束转办</button>}
     {canPrice&&<button className="ab-next" disabled={busy} onClick={()=>handoff('price')}>批量核价</button>}
     {allReady&&<button className="ab-next" disabled={busy} onClick={()=>handoff('request')}>填写开票申请</button>}
    </header>
    {review&&!allReady&&<small>仅全部符合申请条件时可转开票。{session.role==='sales'?'待核价请联系管理员。':''}</small>}
   </footer>
  </>}
  {form&&(form.items?<InvoiceRequest {...form} close={back} onSaved={()=>window.dispatchEvent(new Event('invoice-changed'))}/>:<React.Suspense fallback="正在打开原单…"><SalesDesk {...form} session={session} close={back}/></React.Suspense>)}
 </section>
}
