import {OrderDisplayBrand} from './OrderSource.jsx'
import React,{useState} from 'react'
import {Button,Tag,money} from './ui.jsx'
import {useRead} from './liveApi.js'
import InvoiceRequest from './InvoiceRequest.jsx'
import {invoiceStages,invoiceNeeds,orderInvoiceEntry} from './SalesInvoiceStatus.jsx'

export function ProductInfo({data,row}){
  const live=data.live?.row||row
  const display=data.display
  return <div className="sd-facts" aria-label="进项商品资料">
    <div><small>商品名称</small>{display?.name||row.goods_name||'未提供'}</div>
    <div><small>规格</small>{display?.spec||live.spec||'未提供'}</div>
    <div><small>条码</small>{display?.barcode||live.barcode||'未提供'}</div>
    <div><small>SKU</small>{data.line?.sku||row.sku||'未提供'}</div>
  </div>
}

export function SaleSummary({data,row}){
  const line=data.line
  return <section className="sd-section">
    <div className="between"><h3>{line?.client||data.distribution?.client||row.source_client||'客户待核对'}</h3>
      <Tag tone={line?'green':'amber'}>{line?'已核价':'待核价'}</Tag></div>
    <OrderDisplayBrand row={data.live?.row||row} fallback={line?.brand}/><p>销售　{line?.owner||line?.attribution?.owner||row.source_salesperson||'未分配'}</p>
    {line?<div className="sd-facts">
      <div><small>对下单价</small>{money(line.sale)}</div><div><small>核定销售额</small>{money(data.totals.gross)}</div>
      <div><small>已确认退款</small>{money(data.totals.refund)}</div><div><small>销售净额</small><b>{money(data.totals.net)}</b></div>
    </div>:<p className="sub">可先登记开票需求，核价完成后再提交申请。</p>}
  </section>
}

export function SalesApplication({row,save,version,edit,refresh,submitted,invoiceToken}){
  const [show,open]=useState(false)
  const {data,error,retry}=useRead('/api/sales-desk?'+new URLSearchParams({view:'invoice_meta',ids:JSON.stringify([row.line_id])}),{paused:show})
  if(error)return <p role="alert">{error} <Button onClick={retry}>重试</Button></p>
  if(!data)return <p role="status">读取中…</p>
  const item=[...data.items,...data.unpriced].find(r=>r.line_id===row.line_id)
  if(!item||version!==data.version||invoiceToken&&item.invoice_token!==invoiceToken)return <p role="alert">申请资料已变化，请重新核对。<Button onClick={()=>{refresh();retry()}}>核对订单</Button></p>
  const entry=orderInvoiceEntry(row,item)
  const locked=!edit||item.need_lock||!['none','unpriced','returned'].includes(item.status)
  return <div className="stack">
    <div className="between"><h3>客户开票需求</h3><Tag>{invoiceStages[entry.stage]?.[0]}</Tag></div>
    <div role="group" aria-label="开票需求" className="row">
      {Object.entries(invoiceNeeds).map(([value,title])=><Button key={value}
        aria-pressed={entry.need===value} kind={entry.need===value?'primary':'plain'} disabled={!!locked||!!item.distribution_hold&&['normal','special'].includes(value)}
        onClick={()=>value!==entry.need&&save('invoice_need',()=>({invoice_need:value,invoice_token:invoiceToken}))}>{title}</Button>)}
    </div>
    {item.need_lock||item.distribution_hold||item.hold?<p className="sub">{item.need_lock||item.distribution_hold||item.hold}</p>:
      <p className="sub">{entry.need==='none'?'此单无需开票，不进入开票池。':entry.priced?'选票种后自动保存，提交后由财务审核。':'需求会自动保存，核价后可提交申请。'}</p>}
    {edit&&entry.priced&&(entry.need!=='none'||item.invoice_request)&&<div>
      <Button kind="soft" onClick={()=>open(true)}>{entry.eligible?'申请开票':entry.needsTax?'核对抬头':'查看进度'}</Button>
    </div>}
    {show&&<InvoiceRequest items={[item]} version={data.version} close={()=>open(false)}
      onSaved={()=>{window.dispatchEvent(new Event('invoice-changed'));submitted()}}/>}
  </div>
}
