import React from 'react'
import {statuses} from '../../static/order-reader.js'
import {money,Tag} from './ui.jsx'
import {canViewLogistics} from './moduleAccess.js'
import './orderSource.css'

export function DistributionTerms({terms}){
  if(!terms)return null
  return <div className="os-task row" aria-label="本地分销关系">
    <Tag tone={terms.consistent?'green':'amber'}>{terms.state}</Tag>
    {terms.linked&&<><span>分销客户　{terms.client}</span><span>结算主体　{terms.entity}</span>
      {terms.price_cents!=null&&<span>协议单价　{money(terms.price_cents)}</span>}</>}
  </div>
}

export function orderStatus(row){
  return row.status_name||statuses.get(String(row.status))||(row.status?'状态码 '+row.status:'状态未提供')
}

// The order, audit and logistics statuses come from three distinct source fields.
export function AuditTag({value}){
  const tone=value==='待审核'?'amber':value==='审核中'?'info':value==='已审核'?'green':'gray'
  return <Tag tone={tone}>{value||'未提供'}</Tag>
}

export function OrderLogistics({row,session,go,compact=false}){
  const pendingAudit={'1010':'待审核','1020':'审核中'}[String(row.status)]
  if(!canViewLogistics(session))return compact?(pendingAudit?<AuditTag value={pendingAudit}/>:orderStatus(row)):null
  const status=orderStatus(row)
  const search=row.order_no||row.web_order_no
  const tracking=row.logistics_status||'未提供'
  const audit=pendingAudit||row.audit_status
  return <div className={compact?'os-task':'os-task row'}>
    {compact&&status!==audit&&status!==row.logistics_status&&<div>{status}</div>}
    <div><span className="sub">审核 </span><AuditTag value={audit}/></div>
    <div><span className="sub">物流 </span>{go&&search?
      <button type="button" aria-label={'查看物流 '+search+' '+tracking} onClick={()=>go({page:'trade',view:'wms',q:search})}>{tracking} ›</button>:tracking}</div>
    {row.logistics_evidence==='historical'&&<small className="sub">同单历史物流凭据{!compact&&row.logistics_observed_at?' · '+row.logistics_observed_at:''}</small>}
    {!compact&&row.logistics_evidence==='identity_mismatch'&&<small className="sub">历史物流未采用：身份或状态未核对</small>}
    {!compact&&row.logistics_evidence==='not_collected'&&<small className="sub">本次未同步物流凭据</small>}
    {!compact&&(row.tracking_no||row.carrier||row.shipped_at||row.signed_at)&&<div className="sub">
      {[row.carrier,row.tracking_no,row.shipped_at&&'发货 '+row.shipped_at,row.signed_at&&'签收 '+row.signed_at].filter(Boolean).join(' · ')}
    </div>}
  </div>
}

// Keep the order's warehouse separate from the item's inventory warehouse.
export function ProductSource({row,showWarehouse=true,showCategory=false}){
  const warehouse=row.warehouse_name||row.warehouse_code
  const values=[row.goods_type,showCategory&&row.category,row.combo_name||row.combo_sku,showWarehouse&&(warehouse||row.inventory_warehouse_name)]
  if(showCategory&&clean(row.goods_type)===clean(row.category))values[1]=null
  const text=values.filter(Boolean).join(' · ')
  return text?<div className="sub os-product">{text}</div>:null
}

export function OrderDisplayBrand({row,fallback,compact=false}){
  const brand=row.display_brand||fallback||row.source_brand
  const source=row.display_brand?row.brand_source:!fallback&&row.source_brand?'吉客云原单':''
  if(!brand)return null
  return <div className={compact?'sub os-product':'os-product'}>品牌　{brand}{source&&<small> · {source}</small>}</div>
}

export function OrderAdminCost({row, session}){
  const value=row.admin_cost
  if(session.role!=='admin'||!value)return null
  const notes={unsettled:'未核算', missing:'未取得', conflict:'来源冲突', manual:'管理员补录'}
  return <div className="sub os-product">出库成本单价　{Number.isSafeInteger(value.cost_cents)?money(value.cost_cents):'待核对'}
    {notes[value.cost_state]&&<small> · {notes[value.cost_state]}</small>}
    {Number.isSafeInteger(value.stock_cost_cents)&&<div>库存成本参考　{money(value.stock_cost_cents)}{value.stock_cost_as_of&&<small> · {value.stock_cost_as_of.slice(0,10)}</small>}</div>}
  </div>
}

function clean(value){
  return typeof value==='string'?value.trim():''
}

function warehouseFacts(row){
  const shipping=clean(row.warehouse_name), inventory=clean(row.inventory_warehouse_name), code=clean(row.warehouse_code)
  const withCode=(name)=>[name,code!==name&&code].filter(Boolean).join(' · ')
  if(shipping&&inventory===shipping)return [['仓库',withCode(shipping)]]
  return [['发货仓库',withCode(shipping)],['库存仓库',inventory]]
}

export function SourceFacts({row,shown={},promoGiftNote=false}){
  const other=(label,value,above)=>[label,clean(above)!==clean(value)?value:null]
  const facts=[
    ['网店子订单号',row.web_sub_order_no],
    other('原单货品名',row.goods_name,shown.name),other('原单货号',row.sku,shown.sku),
    other('货品类型',row.goods_type,shown.goodsType),other('货品分类',row.category,shown.category),
    other('组合名称',row.combo_name,shown.comboName),other('组合货号',row.combo_sku,shown.comboCode),
    other(promoGiftNote?'主品（交易品名）':'交易品名',row.trade_goods_name,shown.name),other('交易货号',row.trade_sku,shown.sku),
    other(promoGiftNote?'赠品／到手说明':'交易规格',row.trade_spec,shown.spec),
    other('货品单位',row.unit,shown.unit),other('交易单位',row.trade_unit,shown.unit),
    ...warehouseFacts(row),
    other('吉客云原始品牌',row.source_brand,shown.brand),['销售平台',row.source_platform],['平台编码',row.platform_code],
    ['原单销售单价',Number.isSafeInteger(row.source_sale_unit_cents)&&money(row.source_sale_unit_cents)],
    ['终端单价',Number.isSafeInteger(row.source_customer_unit_cents)&&money(row.source_customer_unit_cents)]
  ].filter(([,value])=>typeof value==='string'?clean(value):value)
  if(!facts.length)return null
  return <dl className="os-facts" aria-label="吉客云原单资料">
    {facts.map(([label,value])=><div key={label}><dt>{label}</dt><dd>{value}</dd></div>)}
  </dl>
}

export function OriginalGoodsMeta({row,archive}){
  return <div className="os-goods-meta">
    {row.sku&&<span>SKU <b>{row.sku}</b></span>}
    {row.spec&&<span>规格 <b>{row.spec}</b></span>}
    {row.barcode&&<span>条码 <b>{row.barcode}</b></span>}
    {archive}
  </div>
}

export function ReviewIssues({issues,open}){
  if(!issues?.length)return null
  if(open)return <button type="button" className="os-review" title={issues.join('、')} onClick={open}>
    待复核 · {issues[0]}{issues.length>1?' 等 '+issues.length+' 项':''} ›
  </button>
  return <div className="os-reasons" aria-label="待复核原因">
    <b>待复核</b>　{issues.join('、')}
  </div>
}
