import React,{useMemo,useState} from 'react'
import {Button} from './ui.jsx'
import {useRead} from './liveApi.js'
import {stockBindings,stockMovements,groupLines,lineReceipts,canCheckSales} from './stockEvidence.js'

const salesURL=query=>'/api/sales-desk?'+new URLSearchParams(query)
const qty=v=>Number.isSafeInteger(v)?v:'待核'

function ReadState({request}){
  if(request.loading)return <small role="status">正在查阅凭证…</small>
  return <p role="alert">此项凭证未能读取，请确认权限和数据范围。<Button kind="link" onClick={request.retry}>重试</Button></p>
}

function ReturnReceipts({binding,sale,row}){
  const read=useRead(salesURL({view:'line',line_id:sale.line_id}))
  if(!read.data)return <ReadState request={read}/>
  const receipts=lineReceipts(binding,sale,read.data)
  if(!receipts)return <small>原单或仓库归属已变化，请重新核对销售记录。</small>
  return receipts.length?receipts.map(({id,proposal:p})=><div className="sub" key={id}>
    回库凭据 {p.reference} · {p.received_on} · {qty(p.qty)} 件 · 实收仓 {p.warehouse}
    {![row.warehouseName,row.warehouseId,row.warehouseCode].filter(Boolean).includes(p.warehouse)&&
      <b> · 与所选仓名称或编号不一致，请核对</b>}
  </div>):<small>未查到已核准的回库凭据。</small>
}

function GroupEvidence({report,row,binding}){
  const [receipt,pick]=useState(null)
  const [limit,show]=useState(5)
  const read=useRead(salesURL({view:'group',group:binding.group.code}))
  const result=useMemo(()=>read.data&&groupLines(report,row,binding,read.data),[report,row,binding,read.data])
  if(!read.data)return <ReadState request={read}/>
  if(!result)return <small>团次资料不一致，请重新载入库存。</small>
  return <>
    <small>按该团当前排期查到 {result.rows.length} 条自动归团的已核价销售行。已排除其他商品、人工归团或有歧义的记录 {result.omitted} 条。未核价订单请按货号另查。</small>
    {result.rows.slice(0,limit).map(s=><div className="se-row" key={s.line_id}>
      <b>{s.order_no} · 下单 {qty(s.qty)} 件</b>
      <div>拦截 {qty(s.intercepted)} · 换出 {qty(s.out_qty)} · 应退回 {qty(s.expected_return)} · 已核凭据 {qty(s.verified_return)} · 待核 {qty(s.unverified_return)}</div>
      {s.verified_return>0&&<Button kind="link" onClick={()=>pick(receipt===s.line_id?null:s.line_id)}>
        {receipt===s.line_id?'收起凭据':'查实收仓和回库凭据'}</Button>}
      {receipt===s.line_id&&<ReturnReceipts binding={binding} sale={s} row={row}/>}
    </div>)}
    {result.rows.length>limit&&<Button onClick={()=>show(limit+10)}>更多销售行</Button>}
  </>
}

function Movements({keys}){
  const [limit,show]=useState(5)
  const read=useRead('/api/trade/moves')
  const rows=useMemo(()=>Array.isArray(read.data?.rows)?stockMovements(read.data.rows,keys):null,[read.data,keys])
  if(!rows)return <ReadState request={read}/>
  return <details className="se-rows" open={rows.length>0}>
    <summary>内部库存流水 · {rows.length} 条</summary>
    {rows.slice(0,limit).map(m=><div className="se-row" key={m.id}>
      <b>{m.occurred_on} · {m.reason}</b>
      <div>变动 {qty(m.delta)} · 结存 {qty(m.ending)} · 单据 {m.ref}</div>
      <small>{m.owner} · {m.warehouse} · SKU {m.sku}</small>
    </div>)}
    {rows.length>limit&&<Button onClick={()=>show(limit+10)}>更多库存流水</Button>}
  </details>
}

function Evidence({report,row}){
  const [index,select]=useState(0)
  const read=useRead('/api/trade/groups')
  const result=useMemo(()=>Array.isArray(read.data?.rows)?stockBindings(report,row,read.data.rows):null,
    [read.data,report,row])
  if(!result)return <ReadState request={read}/>
  const {bound,keys,warning}=result
  const binding=bound[index]
  return <>
    {warning&&<p className="live-warn">{warning}</p>}
    {binding&&<>
      <label>已绑定团次 · {bound.length} 个
        <select value={index} onChange={e=>select(Number(e.target.value))}>
          {bound.map(({group:g},i)=><option key={g.code} value={i}>{g.code} · {g.name}</option>)}
        </select>
      </label>
      <small>{binding.group.starts_at} 至 {binding.group.ends_at} · {binding.item.warehouse} · SKU {binding.item.sku}</small>
      <GroupEvidence key={binding.group.code} {...{report,row,binding}}/>
    </>}
    {keys.size>0&&<Movements keys={keys}/>}
    <small>仅查 ERP 已记录的团次、回库凭据和内部库存流水。团次履约仓与实收仓可能不同，销售件数不能直接冲减快照。</small>
  </>
}

export default function StockEvidence({session,report,row}){
  const [open,toggle]=useState(false)
  if(!canCheckSales(session)||report?.kind!=='inventory')return null
  return <section className="se-panel" aria-label="库存凭证追溯">
    <div className="between"><b>库存凭证追溯</b>
      <Button kind="soft" aria-expanded={open} onClick={()=>toggle(!open)}>{open?'收起凭证':'查销售、退回和库存流水'}</Button></div>
    <small>请向仓库核对原始的盘点、入库、出库和占用记录。仅凭分仓快照无法确认负库存原因。</small>
    {open&&<Evidence report={report} row={row}/>}
  </section>
}
