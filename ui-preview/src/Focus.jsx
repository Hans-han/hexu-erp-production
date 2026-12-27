import InvoicePath from './InvoicePath.jsx'
import {ScheduleList} from './ReportSchedule.jsx'
import React,{useState,useEffect,useRef} from 'react'
import {post} from './liveApi.js'
import {Button,Drawer} from './ui.jsx'
import {invoiceNeeds,invoiceStages} from './SalesInvoiceStatus.jsx'
import {canVisit} from './moduleAccess.js'
import './focus.css'
const Brief=React.lazy(()=>import('./Brief.jsx'))
const request=(focus,values={},signal)=>post('/api/agent/chat',{focus,...values},{signal})
const fmt=n=>n.toLocaleString('zh-CN')
const day=()=>new Date(Date.now()+28800000).toISOString().slice(0,10)
const params={filter:'全部',offset:0,q:''}
function Chain({order,admin,close,move,openDesk}){
 const [d,set]=useState(null),[error,fail]=useState(''),[busy,wait]=useState(false)
 useEffect(()=>{
  const controller=new AbortController()
  request('detail',{order},controller.signal).then(set).catch(e=>{if(!controller.signal.aborted)fail(e.message)})
  return ()=>controller.abort()
 },[order])
 async function assign(person){
  if(busy||!window.confirm('确认将 '+order+' '+(person?'交给 '+person.name+' 跟进':'释放回待认领状态')+'？不会改变订单归属及数据权限。'))return
  wait(true);fail('')
  try{set(await request('assign',{order,ticket:d.ticket,rev:d.rev,target:person?.id??null}))}
  catch(e){fail(e.message)}
  finally{wait(false)}
 }
 const first=d?.rows[0]
 return <Drawer title={'订单全程 · '+order} onClose={close} canLeave={()=>!busy} footer={<div className="row">{['上一单','下一单'].map((title,i)=><Button key={title} disabled={busy||!move[i]} onClick={move[i]}>{title}</Button>)}</div>}>
  <div className="stack fc-detail">
   {error&&<p role="alert">{error}</p>}
   {!d&&!error&&<p>正在匹配原单、物流与财务记录…</p>}
   {d&&<>
    <div><b>{first.source_client||'客户待核'}</b><p>下单 {first.ordered_at} · 订单快照 {d.observed}</p></div>
    <section><b>跟进人 · {d.holder||'待认领'}</b>
    <div className="row">{d.choices.map(p=><Button key={p.id} disabled={busy} onClick={()=>assign(p)}>{admin?'分配给 '+p.name:d.mine?'转给 '+p.name:'认领整单'}</Button>)}
    {d.holder&&(admin||d.mine)&&<Button disabled={busy} onClick={()=>assign(null)}>释放订单</Button>}</div>
    <small>仅可分给已获整单权限的销售。跟进人不改变业绩归属。</small>
    {!!d.changes.length&&<details><summary>变更记录</summary>{d.changes.map((x,i)=><p key={i}>{new Date(x.at).toLocaleString('zh-CN')} · {x.name}</p>)}</details>}</section>
    {d.rows.map(r=><section key={r.line_id}>
     <b>{r.goods_name} × {r.qty}</b><p>{r.sku} · 网店单号 {r.web_order_no||'未提供'}</p>
     <dl>{[['审核',r.audit_status||r.status_name],['物流',[r.logistics_status,r.carrier,r.tracking_no,r.warehouse_name].filter(Boolean).join(' · ')],['核价',r.priced?'已登记':'未核价'],['开票',r.need==='none'?'无需开票':[invoiceStages[r.invoice]?.[0],invoiceNeeds[r.need]].filter(Boolean).join(' · ')],['应收',r.cash],['售后',r.after+' 条工单']].map(([k,v])=><div key={k}><dt>{k}</dt><dd>{v||'暂无记录'}</dd></div>)}</dl>
     <InvoicePath compact status={r.invoice} need={r.need}/>
     <div className="row">{(admin?[['price','核价'],['invoice','财务核票'],['receivable','应收'],['after','售后']]:[['sale','销售单'],['after','售后']]).map(([initial,label])=><Button disabled={busy} key={initial} onClick={()=>{close();openDesk('sales-desk',{order:r,initial})}}>{label}</Button>)}</div>
    </section>)}
   </>}
  </div>
 </Drawer>
}

export default function Focus({session,home,go,openDesk}){
 const admin=session.role==='admin',orders=home&&session.localContext==='acceptance'
 const key='hexu.focus.v1.'+session.username+session.role
 const [layout,layoutSet]=useState(()=>{try{const v=JSON.parse(localStorage.getItem(key));if(Array.isArray(v))return v}catch{}return null})
 const [expanded,configureList]=useState(false)
 const [editing,edit]=useState(false),[settings,configure]=useState(false)
 const [query,choose]=useState(params),[input,enter]=useState(''),[d,set]=useState(null),[err,fail]=useState(''),[index,select]=useState(null)
 const [pins,pin]=useState([])
 const [watchData,update]=useState({watches:[]}),[notice,tell]=useState(''),[report,display]=useState(null)
 const generation=useRef(0)
 const changed=values=>{select(null);set(null);choose({...query,offset:0,...values})}
 useEffect(()=>{
  if(!orders)return
  const c=new AbortController()
  fail('')
  request('queue',query,c.signal).then(x=>{if(!c.signal.aborted)set(x)}).catch(e=>{if(!c.signal.aborted)fail(e.message)})
  return ()=>c.abort()
 },[orders,query])
 async function act(op,ref){
  const n=++generation.current
  try{
   const data=await request(op,{ref})
   if(n===generation.current){pin(data.pins);update(data);tell('')}
  }catch(e){if(n===generation.current){tell(e.message);if([401,403].includes(e.status)){pin([]);update({watches:[]});display(null);set(null)}}}
 }
 useEffect(()=>{
  const poll=()=>{if(!document.hidden)act('tick')}
  const timer=setInterval(poll,60000)
  const onChange=()=>act('tick')
  poll()
  document.addEventListener('visibilitychange',poll)
  window.addEventListener('hexu:watch',onChange)
  return ()=>{generation.current++;clearInterval(timer);document.removeEventListener('visibilitychange',poll);window.removeEventListener('hexu:watch',onChange)}
 },[])
 async function read(w){
  try{const r=await post('/api/agent/chat',{brief:'restore',ref:w.ref});display(r);act('seen',w.ref)}
  catch(e){tell(e.message)}
 }
 const links=[['orders','销售单',{page:'trade',view:'orders'}],['performance','销售业绩',{page:'trade',view:'performance'}],
 ['bulk','批量开票',admin&&{page:'desk',work:{name:'sales-desk',initial:'bulk'}}],
 ['invoice','开票审核',admin&&{page:'desk',work:{name:'sales-desk',initial:'pool'}}],
 ['batch','批量核价',admin&&{page:'desk',work:{name:'sales-desk',initial:'batch'}}],
 ['collection','未核销',{page:'desk',work:{name:'collection-desk',initial:'unpaid'}}],
 ['follow','跟进提醒',{page:'sales_follow'}],['repurchase','复购提醒',{page:'repurchase'}],['check','订单校对',{page:'crosscheck'}],
 ['wms','物流',admin&&{page:'trade',view:'wms'}],['finance','财务',admin&&{page:'finance',view:'summary'}],
 ['ads','广告余额',admin&&{page:'ads',view:'accounts'}],['archive','资料空间',{page:'archive'}]].filter(x=>x[2]&&canVisit(session,x[2]))
 const selected=(layout||links.slice(0,6).map(l=>l[0])).map(id=>links.find(l=>l[0]===id)).filter(Boolean)
 function save(items){layoutSet(items);try{localStorage.setItem(key,JSON.stringify(items))}catch{tell('当前浏览器不能保存布局')}}
 const unread=watchData.watches.filter(w=>w.unread).length
 if(!home&&!unread&&!settings&&!report)return null
 return <section className="fc panel" aria-label="个人任务中心">
  <div className="between"><strong>{home?'我的工作台':'有新的报表提醒'}</strong>
   <div className="row">
    <button className="fc-link" onClick={()=>configure(!settings)}>定时报告 {unread>0&&<b>{unread}</b>}</button>
    {orders&&<button className="fc-link" onClick={()=>edit(!editing)}>{editing?'完成':'自定义常用功能'}</button>}
   </div>
  </div>
  {notice&&<p role="alert">{notice}</p>}
  {settings&&<ScheduleList data={watchData} read={read} stop={ref=>act('stop',ref)}/>}
  {home&&pins.length>0&&<div className="fc-links">{pins.map(w=><span key={w.ref}><button onClick={()=>read(w)}>{w.text}</button><button aria-label={'取消固定 '+w.text} onClick={()=>act('unpin',w.ref)}>×</button></span>)}</div>}
  {report&&<Drawer title="我的报告" onClose={()=>display(null)}><React.Suspense fallback="载入报告…"><Brief result={report} session={session}/></React.Suspense></Drawer>}
  {orders&&<>
   <div className="fc-links">{selected.map(([id,label,route],i)=><button key={id} draggable={editing} onDragStart={e=>e.dataTransfer.setData('text/plain',id)} onDragOver={e=>editing&&e.preventDefault()} onDrop={e=>{
    if(!editing)return
    e.preventDefault();const ids=selected.map(x=>x[0]),j=ids.indexOf(e.dataTransfer.getData('text/plain'))
    if(j>=0){ids.splice(i,0,...ids.splice(j,1));save(ids)}
   }} onClick={()=>editing?save(selected.map(x=>x[0]).filter(x=>x!==id)):route.work?openDesk(route.work.name,route.work):go(route)}>{label}{editing?' ×':''}</button>)}</div>
   {editing&&<div className="fc-links"><small>拖动排序，点击移除或添加</small>{links.filter(x=>!selected.includes(x)).map(([id,label])=><button key={id} onClick={()=>save([...selected.map(x=>x[0]),id])}>＋ {label}</button>)}<Button onClick={()=>save(links.slice(0,6).map(l=>l[0]))}>恢复默认</Button></div>}
   {err?<p role="alert">{err} <Button onClick={()=>changed(query)}>重试</Button></p>:!d?<p role="status">正在整理订单待办…</p>:<>
    <div className="fc-counts">{Object.entries(d.counts).map(([label,n])=><button key={label} aria-pressed={query.filter===label} onClick={()=>{configureList(true);changed({filter:label})}}><small>{label}</small><strong>{fmt(n)}</strong></button>)}</div>
    <div className="between"><small>{query.q?'全部历史匹配':'截至 '+d.through+' 的近 30 天'} · 按订单去重，分类可重叠{d.through<day()?' · 历史快照，非实时':''}</small>
    <Button onClick={()=>configureList(!expanded)}>{expanded?'收起订单':'展开订单'}</Button></div>
    {expanded&&<><form className="row" onSubmit={e=>{e.preventDefault();changed({q:input.trim(),filter:'全部'})}}><input placeholder="双单号、客户、商品或 SKU" aria-label="查历史订单" maxLength={100} value={input} onChange={e=>enter(e.target.value)}/><Button type="submit">查询</Button>{query.q&&<Button onClick={()=>{enter('');changed(params)}}>重置</Button>}</form>
     {d.rows.map((r,i)=><button className="fc-order" key={r.order} onClick={()=>select(i)}><b>{r.order}</b><small>{r.day} · {r.count} 行</small><span>{r.labels.join(' · ')||'查看详情'} ›</span></button>)}
     {!d.rows.length&&<p>没有匹配的订单</p>}
     <div className="row"><Button disabled={!query.offset} onClick={()=>changed({offset:query.offset-12})}>上一页</Button>{1+query.offset/12}<Button disabled={query.offset+12>=d.counts[query.filter]} onClick={()=>changed({offset:query.offset+12})}>下一页</Button></div>
    </>}
    {index!==null&&d.rows[index]&&<Chain key={d.rows[index].order} order={d.rows[index].order} admin={admin} close={()=>changed(query)} openDesk={openDesk} move={[-1,1].map(delta=>d.rows[index+delta]?()=>select(index+delta):null)}/>}
   </>}
  </>}
 </section>
}
