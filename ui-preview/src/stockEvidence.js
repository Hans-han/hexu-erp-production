import {csvCell} from './invoiceRows.js'
import {hasModule,restrictedPreview} from './moduleAccess.js'
import {resolveGroupStock, stockRowCheck} from './liveTrade.js'
import {stockUnit, stockSpec} from './stockDisplay.js'

export const canCheckStock=session=>Boolean(session?.username&&!restrictedPreview(session)&&
  !session.ad_scoped&&!session.ai_reader&&['admin','operations','finance','editor'].includes(session.role)&&
  hasModule(session,'trade'))
export const canCheckSales=session=>Boolean(canCheckStock(session)&&hasModule(session,'sales')&&
  session.desk_access?.includes('/api/sales-desk')&&session.desk_writes?.includes('/api/sales-desk'))

const text=v=>typeof v==='string'?v.trim():Number.isSafeInteger(v)?String(v):''
const bindingKeys=['ownerId','warehouseId','skuId','quantityId','unitName']
const movementKey=item=>JSON.stringify([item.sku,item.warehouse,item.owner])

// Match through the saved Jackyun binding, never by display name or barcode alone.
export function stockBindings(report,row,groups){
  const resolved=resolveGroupStock({jackyun:report},{jackyun_binding:row})
  if(!resolved.row)return {bound:[],keys:new Set(),warning:resolved.warning}
  const bound=[],keys=new Set(),conflicts=new Set()
  for(const group of groups){
    for(const item of group.items||[]){
      const binding=item.jackyun_binding
      const key=movementKey(item)
      if(!binding||!bindingKeys.every(k=>text(binding[k])===text(row[k]))||
          !text(item.owner)||!text(item.warehouse)||!text(item.sku)||
          ![text(row.skuBarcode),text(row.skuId)].includes(item.sku)||
          ![text(row.warehouseId),text(row.warehouseName),text(row.warehouseCode)].includes(item.warehouse)){
        conflicts.add(key)
        continue
      }
      bound.push({group,item})
      keys.add(key)
    }
  }
  // ERP movement references contain internal SKU, warehouse and owner but no
  // group. Never assign them if this triple also appears under another binding.
  const ambiguous=[...keys].some(key=>conflicts.has(key))
  for(const key of conflicts)keys.delete(key)
  const warning=!bound.length?'没有可唯一确认的团次绑定，无法据此归属出入库流水。':
    ambiguous?'同一内部货主、仓库和 SKU 含不同或缺失绑定，已排除这些流水。':''
  return {bound,keys,warning}
}

export function stockMovements(rows,keys){
  return rows.filter(r=>keys.has(movementKey(r)))
}

export function groupLines(report,row,{group,item},result){
  if(result?.code!==group.code||!Array.isArray(result.rows))return null
  const codes=new Set([item.sku,row.goodsNo].filter(Boolean))
  // Multiple warehouses of this SKU can occur in a group, and a manually
  // assigned alias need not be this SKU. Omit ambiguous rows entirely.
  const ambiguous=new Set(),others=new Set()
  const dimension=r=>JSON.stringify([text(r.ownerId),text(r.skuId)])
  for(const other of group.items){
    if(other===item)continue
    ambiguous.add(other.sku)
    if(other.jackyun_binding)others.add(dimension(other.jackyun_binding))
  }
  if(others.size)for(const stock of report.rows)if(others.has(dimension(stock)))ambiguous.add(stock.goodsNo)
  const rows=result.rows.filter(r=>codes.has(r.sku)&&!ambiguous.has(r.sku)&&!r.manual)
  return {rows,omitted:result.rows.length-rows.length}
}

export function lineReceipts({group,item},sale,result){
  const line=result?.line,match=line?.group_match
  if(!line||line.hold||line.source?.line_id!==sale.line_id||line.source.order_no!==sale.order_no||
     line.sku!==sale.sku||match?.code!==group.code||match.manual||match.warehouse!==item.warehouse||
     match.owner!==item.owner||!Array.isArray(result.return_history))return null
  const approved=result.return_history.filter(r=>r.state==='approved'&&r.proposal)
  if(line.verified_return!==sale.verified_return||
      approved.reduce((sum,r)=>sum+r.proposal.qty,0)!==line.verified_return)return null
  return approved
}

export function stockIssuesCSV(groups,report){
  const rows=[['库存快照时间','同步时间','货主 ID','货主','仓库 ID','仓库','库存记录 ID','SKU ID','货号',
    '条码','品名','规格','原始单位','展示单位','现存','锁定','正品可用','渠道预留','分仓异常','锁定复核',
    '待核凭据','仓库复核结果','复核人']]
  for(const group of groups)for(const {row:r,reason} of group.issues){
    rows.push([report.end,report.observed_at,r.ownerId,r.ownerName,r.warehouseId,r.warehouseName||r.warehouseCode,
      r.quantityId,r.skuId,r.goodsNo,r.skuBarcode,r.goodsName,stockSpec(r),r.unitName,stockUnit(r),
      r.currentQuantity??'未提供',r.lockedQuantity??'未提供',r.useQuantity??'未提供',r.reserveQuantity??'未提供',
      reason,stockRowCheck(report,r),'锁定明细、盘点、入库、发货及退回单','',''])
  }
  return '\uFEFF'+rows.map(row=>row.map((v,i)=>{
    const s=String(v??'').replace(/[\r\n\t]/g,' ')
    if(i>=14&&i<=17&&/^-?\d{1,12}(?:\.\d{1,3})?$/.test(s))return s
    if(i>=14&&i<=17&&/^-?\d+(?:\.\d+)?$/.test(s))return csvCell("'"+s)
    return csvCell(s)
  }).join(',')).join('\r\n')
}
