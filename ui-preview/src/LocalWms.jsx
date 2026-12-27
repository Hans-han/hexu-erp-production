import React,{useEffect,useLayoutEffect,useRef,useState} from 'react'
import {IconTruck,IconArrowUpRight} from '@tabler/icons-react'
import {Button,Drawer,Tag,number} from './ui.jsx'
import {AuditTag} from './OrderSource.jsx'
import {canViewLogistics} from './moduleAccess.js'
import {orderRouteFromLogistics,wmsInitialFilters} from './liveTrade.js'
import {useRead} from './liveApi.js'
import './localWms.css'

const limit=50
const all={offset:0,query:'',audit:'',logistics:'',warehouse:'',evidence:''}
const text=v=>typeof v==='string'||Number.isFinite(v)?String(v).trim():''
const date=v=>text(v).replace('T',' ').slice(0,19)||'未提供'
const evidenceNote=row=>row.logistics_evidence==='historical'?'已核对同单 · 历史物流快照':
  row.logistics_evidence==='identity_mismatch'?'历史单身份或状态未核对，不采用':
  row.logistics_evidence==='not_collected'?'本次未同步物流凭据':''
const isCount=v=>Number.isSafeInteger(v)&&v>=0
const isCounts=v=>v&&typeof v==='object'&&!Array.isArray(v)&&Object.values(v).every(isCount)
function validate(data,offset){
  if(data.state==='unconfigured')return data
  if(!['ready','stale'].includes(data.state)||!isCount(data.total)||!Array.isArray(data.rows)||
    data.rows.length!==Math.max(0,Math.min(limit,data.total-offset))||
    data.rows.some(row=>!row||typeof row!=='object')||
    !isCounts(data.audit_counts)||!isCounts(data.logistics_counts)||!Array.isArray(data.warehouses))throw Error()
  return data
}

// Counts describe the full snapshot. The match count below the filters describes the intersection.
function Facets({label,counts,selected,change,audit}){
  const options=Object.keys(counts)
  const total=Object.values(counts).reduce((sum,n)=>sum+n,0)
  const keys=new Set([...(audit?['待审核','审核中']:[]),...options,selected].filter(Boolean))
  return <div className="lw-facets" role="group" aria-label={label}>
    <span>{label}</span>
    <div>{['',...keys].map(key=><button key={key} type="button" aria-pressed={key===selected}
      onClick={()=>change(key===selected?'':key)}>
      {key||'全部'} <b>{key&&!isCount(counts[key])?'待核实':number(key?counts[key]:total)}</b>
    </button>)}</div>
  </div>
}

function Pager({offset,total,move,bottom}){
  const page=1+offset/limit
  const pages=Math.ceil(total/limit)
  if(pages<=1)return null
  return <nav aria-label={bottom?'物流底部分页':'物流分页'} className="lw-pager">
    <Button disabled={page===1} onClick={()=>move(offset-limit)}>上一页</Button>
    <form key={page} onSubmit={e=>{
      e.preventDefault()
      const next=Number(e.currentTarget.elements.page.value)
      if(Number.isInteger(next)&&next>0&&next<=pages)move((next-1)*limit)
    }}>
      <input type="number" name="page" aria-label="物流页码，回车跳转" min={1} max={pages} required defaultValue={page}/>
      <span> / {number(pages)} 页</span>
      <Button kind="link" type="submit">跳转</Button>
    </form>
    <Button disabled={page>=pages} onClick={()=>move(offset+limit)}>下一页</Button>
  </nav>
}

function Details({row,close,go,session}){
  const items=Array.isArray(row.items)?row.items.filter(Boolean):[]
  const fields=[
    ['订单编号',row.order_no],['网店订单号',row.web_order_no],['客户',row.client],['销售状态',row.status_label||row.status_name],
    ['发货仓库',row.warehouse],['出库单号',row.stockout_no],['快递公司',row.carrier],['快递单号',row.tracking_no],
    ['下单时间',date(row.ordered_at)],['审核时间',date(row.audited_at)],
    ['发货时间',date(row.shipped_at)],['揽收时间',date(row.picked_at)],['签收时间',date(row.signed_at)],
    ['物流凭据来源',evidenceNote(row)],['物流来源采集时间',row.logistics_observed_at],
    ['吉客云处理进度（不代表审核通过）',row.source_audit],['物流轨迹原文',row.source_logistics],['发货单状态',row.source_dispatch]
  ]
  // A merged sale can contain several shop orders. Never ask the sales search
  // to treat a comma-separated list as a single exact external order number.
  const multiple=text(row.web_order_no).includes(',')
  const salesRoute=orderRouteFromLogistics(row,session.today)
  return <Drawer title="物流明细" subtitle={text(row.order_no)||text(row.web_order_no)} className="lw-detail" onClose={close}
    footer={<><Button onClick={close}>返回列表</Button>
      {salesRoute&&<Button kind="primary" onClick={()=>go(salesRoute)}>查看销售单 <IconArrowUpRight size={15}/></Button>}</>}>
    <div className="row"><span>审核 <AuditTag value={text(row.audit_status)}/></span>
      <span>物流 <Tag>{text(row.logistics_status)||'未提供'}</Tag></span></div>
    <dl>{fields.map(([label,value])=><div key={label}><dt>{label}</dt><dd>{text(value)||'未提供'}</dd></div>)}</dl>
    <section className="lw-fulfillment" aria-label="商品履约数量">
      <h3>{row.fulfillment?.state==='partial'?'部分发货 · 仍有待发':'商品履约数量待核'}</h3>
      <p className="sub">当前是订单级物流记录，运单和发货、签收时间不代表全部商品已发。没有逐行出库、待发和退库凭据，不按下单数量或 0 推算。</p>
      <div className="row"><span>已发数量 <b>未知</b></span><span>待发数量 <b>未知</b></span><span>退库数量 <b>未知</b></span></div>
    </section>
    <h3>订单商品{items.length?' · '+items.length+' 行':''}</h3>
    {!items.length?<p className="sub">本次快照未提供商品明细。</p>:items.map((item,index)=>
      <article key={index}>
        <strong>{text(item.goods_name)||'商品名未提供'}</strong>
        <div className="sub">SKU {text(item.sku)||'未提供'}　规格 {text(item.spec)||'未提供'}</div>
        {multiple&&<div className="sub">网店订单号 {text(item.web_order_no)||'未提供'}</div>}
        <div className="between"><span>原单下单数量 {text(item.qty)||'未提供'} {text(item.unit)}</span>
          {!!text(item.sku)&&<Button kind="link" onClick={()=>go({page:'trade',view:'stock',q:text(item.sku)})}>查库存 <IconArrowUpRight size={15}/></Button>}</div>
      </article>)}
  </Drawer>
}

function TaskTable({rows,show}){
  return <div className="table-wrap lw-table">
    <table aria-label="物流任务列表">
      <thead><tr><th>订单编号 / 网店订单号</th><th>客户 / 发货仓库</th><th>审核状态</th><th>物流状态</th>
        <th>快递公司 / 快递单号</th><th>下单 / 发货时间</th><th>操作</th></tr></thead>
      <tbody>{rows.map((r,i)=><tr key={i}>
        <td><Button kind="link" onClick={()=>show(r)}>{text(r.order_no)||'编号未提供'}</Button>
          <div className="sub">网店 {text(r.web_order_no)||'未提供'}</div></td>
        <td>{text(r.client)||'客户未提供'}<div className="sub">{text(r.warehouse)||'仓库未提供'}</div></td>
        <td data-label="审核"><AuditTag value={text(r.audit_status)}/></td>
        <td data-label="物流">{text(r.logistics_status)||'未提供'}{evidenceNote(r)&&<div className="sub">{evidenceNote(r)}</div>}</td>
        <td data-label="快递">{text(r.carrier)||'未提供'}<div className="sub">{text(r.tracking_no)||'单号未提供'}</div></td>
        <td><div>下单 {date(r.ordered_at).slice(0,16)}</div><div className="sub">发货 {date(r.shipped_at).slice(0,16)}</div></td>
        <td><Button kind="link" onClick={()=>show(r)}>明细</Button></td>
      </tr>)}</tbody>
    </table>
  </div>
}

export default function LocalWms({session,go,initial,memory}){
  const initialKey=(initial||'').trim().slice(0,120)
  const [params,setParams]=useState(()=>wmsInitialFilters(memory.wms,initialKey,all))
  const [search,type]=useState(params.query)
  const [composing,compose]=useState(false)
  const [selected,show]=useState(null)
  const [facets,hold]=useState(null)
  const anchor=useRef(null),moving=useRef(false)
  const allowed=canViewLogistics(session)
  const {offset,query,audit,logistics,warehouse,evidence=''}=params
  const dirty=query!==search.trim()
  const [historic,archive]=useState(false)
  const url='/api/local-wms?'+new URLSearchParams({...params,limit,...(historic?{history:1}:{})})
  const {data,loading,error,retry}=useRead(allowed?url:'',{auto:true,paused:!!selected||dirty,validate:d=>validate(d,offset)})
  const ready=data&&data.state!=='unconfigured'
  const options=ready?data:loading?facets:null
  useLayoutEffect(()=>{memory.wms={initial:initialKey,filters:params}},[params,initialKey,memory])
  useEffect(()=>{
    if(!ready){if(!loading)hold(null);return}
    const {audit_counts,logistics_counts,warehouses,tracking_known,tracking_unavailable,restored_tracking,logistics_evidence_counts,state}=data
    hold({audit_counts,logistics_counts,warehouses,tracking_known,tracking_unavailable,restored_tracking,logistics_evidence_counts,state})
    if(offset&&offset>=data.total)setParams(old=>({...old,offset:Math.max(0,Math.ceil(data.total/limit)-1)*limit}))
  },[data,loading,offset])
  useLayoutEffect(()=>{
    if(!moving.current||!anchor.current||!ready)return
    moving.current=false
    anchor.current.focus({preventScroll:true})
    anchor.current.scrollIntoView({block:'start'})
  },[ready,offset])
  useEffect(()=>{
    if(composing||!dirty)return
    const timer=setTimeout(()=>setParams(old=>({...old,offset:0,query:search.trim()})),300)
    return ()=>clearTimeout(timer)
  },[composing,dirty,search])
  if(!allowed)return null
  function filter(change){setParams({...params,offset:0,query:search.trim(),...change})}
  function clear(){type('');setParams(all)}
  function move(next){
    if(offset===next)return
    moving.current=true
    setParams({...params,offset:next})
  }
  const filtered=!!(query||search||audit||logistics||warehouse||evidence)
  const busy=loading||dirty
  return <section className="panel lw-panel">
    <div className="panel-head">
      <h2><IconTruck size={20}/> 物流工作台</h2>
      {session.historyAccess&&<button type="button" className="btn" onClick={()=>{archive(!historic);hold(null);clear();show(null)}}>{historic?'返回近期物流':'查历史物流'}</button>}
      <small>吉客云只读快照{ready&&data.start&&data.end?' · '+data.start.slice(0,10)+' 至 '+date(data.end).slice(0,16):''}
        {ready&&data.observed_at&&<> · 数据同步 {date(data.observed_at).slice(0,16)}</>}
        {ready&&data.prepared_at&&<> · 后台计算 {date(data.prepared_at)}</>}</small>
    </div>
    {options&&<div className={options.tracking_unavailable||options.state==='stale'?'live-warn':'sub'} role="status">
      {options.state==='stale'?'系统内历史快照。':''}
      {data?.coverage&&<span>已采集 {data.coverage.days} / {data.coverage.expected} 天。 </span>}
      {isCount(options.tracking_known)&&<strong>快照中有 {number(options.tracking_known)} 单带运单号。 </strong>}
      {options.restored_tracking>0&&<>其中 {number(options.restored_tracking)} 单从已核对的同单历史快照补齐。 </>}
      {options.logistics_evidence_counts?.not_collected>0&&<>{number(options.logistics_evidence_counts.not_collected)} 单未同步物流凭据。 </>}
      {options.logistics_evidence_counts?.identity_mismatch>0&&<>{number(options.logistics_evidence_counts.identity_mismatch)} 单历史资料不匹配，未采用。 </>}
      {options.tracking_unavailable>0&&<>凭据来源显示未启用实时轨迹，不代表没有运单或发货记录。 </>}
      签收仅以已记录的签收时间为准。
    </div>}
    <form className="lw-search" role="search" onSubmit={e=>{e.preventDefault();filter({})}}>
      <input type="search" aria-label="搜索物流" placeholder="订单编号、网店订单号、快递公司或单号" value={search} autoComplete="off"
        maxLength={120} onChange={e=>type(e.target.value)} onCompositionStart={()=>compose(true)} onCompositionEnd={()=>compose(false)}/>
      <select aria-label="发货仓库" value={warehouse} onChange={e=>filter({warehouse:e.target.value})}>
        <option value="">全部仓库</option>
        {[...new Set([warehouse,...(options?.warehouses||[])].filter(Boolean))].map(name=><option key={name}>{name}</option>)}
      </select>
      <Button type="submit" kind="primary">查询</Button>
      <Button type="button" aria-pressed={evidence==='tracking'} onClick={()=>filter({evidence:evidence?'':'tracking'})}>{evidence?'已筛选：有运单':'只看有运单'}</Button>
      {filtered&&<Button kind="link" onClick={clear}>清空筛选</Button>}
    </form>
    {options&&<div className="lw-summary">
      <Facets label="审核状态" audit counts={options.audit_counts} selected={audit} change={audit=>filter({audit})}/>
      <Facets label="物流状态" counts={options.logistics_counts} selected={logistics} change={logistics=>filter({logistics})}/>
    </div>}
    <div className="lw-results" aria-busy={busy} ref={anchor} tabIndex={-1}>
      {busy?<div className="empty" role="status">正在查找物流任务…</div>:
        error?<div className="empty" role="alert">{error} <Button onClick={retry}>重试</Button></div>:
        !ready?<div className="empty" role="status">系统尚无可用的物流快照。</div>:<>
          <div className="between lw-count">
            <span role="status"><b>{number(data.total)}</b> 单{filtered?'符合筛选':''} <small> · 状态数量按全部订单统计</small></span>
            <Pager {...{offset,total:data.total,move}}/>
          </div>
          {!data.rows.length?<div className="empty">{filtered?<>没有符合条件的物流任务。 <Button kind="link" onClick={clear}>查看全部</Button></>:'当前快照没有物流任务。'}</div>:<>
            <TaskTable rows={data.rows} show={show}/>
            <Pager {...{offset,total:data.total,move}} bottom/>
          </>}
        </>}
    </div>
    {selected&&ready&&<Details row={selected} close={()=>show(null)} {...{go,session}}/>}
  </section>
}
