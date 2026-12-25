const yuan = n => Number.isSafeInteger(n) ? (n/100).toFixed(2) : ''

// The review file keeps the requested ticket separate from the registered one.
export function statementRows(rows, invoices, label, groups=[]) {
 const byNumber=new Map(groups.map(g=>[g.side+':'+g.number,g]))
 const detail=(side,no)=>{
   if(!no)return ['','','']
   const g=byNumber.get(side+':'+no.toUpperCase())
   if(!g)return ['','待核对','']
   return [yuan(g.amount),g.issue||(g.verified?'整票金额一致':g.changed?'明细变化需复核':'待核对'),g.actor]
 }
 const fields=invoices?
   ['三方核对状态','复核原因','客户','品牌','订单号','商品行 ID','票种','抬头','税号',
    '台账 SKU','台账品名','原单件数','供货总额','售后净件数','退款后净额',
    '进项票号','上游品名','上游开票数量','上游开票金额','进票数量差异已确认','差异说明',
    '申请品名','申请数量','销票申请金额','申请人','申请日期','开票备注',
    '销项票号','实开票种','实开品名','实开数量','实开金额','实票登记人','实票登记日期']:
   ['下单日','订单号','商品行 ID','状态','客户','品牌','平台','原 SKU','核对 SKU','商品','件数','商品原销售额','价格来源','供货单价','对下单价','供货额','对下销售额',
    '平台费率 %','手续费估算','行运费','行包装费','其他成本','确认退款','售后净额','退回或拦截件数','换出件数','未结工单','工单状态与物流','备注','票种','售后净件数','三方核对状态']
 fields.push('原单核对方式','手工复核日期')
 fields.push('进项整票行合计（跨期勿累加）','进项整票状态','进项复核人','销项整票行合计（跨期勿累加）','销项整票状态','销项复核人','应收明细号')
 if(!invoices)fields.push('应收状态','应收到期日','催收负责人','已收金额','凭证退回','净收金额','未收金额','超收金额','应收复核原因')
 if(invoices)fields.push('外部交接流水','交接登记人','交接日期','红字票及冲减金额（本行）','红字票整票核对','冲减后销项净额','冲减后销项件数','历史申请及原票（不累加）')
 fields.push('下单月状态','跨期调整说明','关联团次','归团状态','实物应退件数','回库凭证已核件数','回库凭证未核件数','拦截件数')
 fields.push('原单品名','上游供应商','进项票品名','吉客云库存品名','内部台账品名','下游销项品名','库存规格','映射审核人')
 if(!invoices)fields.push('上游开票数量','上游开票金额','进项数量差异说明')
 fields.push('实际收货件数','收货凭证号','进项行金额差额','差异票面总额（整票勿累加）','整票金额差异说明','差异核对人','差异核对日期')
 // Append supplier evidence without changing the positions of existing CSV columns.
 if(!invoices)fields.push('进项票号')
 fields.push('进项登记人','进项登记日期','进项品名核对依据','进项更正原因')
 const extended=rows.some(r=>r.source.web_order_no||r.display?.modified||r.source.spec||r.source.barcode)
 if(extended)fields.push('网店订单号','显示品名','规格','条码')
 const records=[fields]
 for(const r of rows){
   const s=r.source,i=r.invoice,a=i?.issued
   if(r.hold||(invoices&&!i))continue
   const saved=r.incoming_invoice,receipt=saved||i
   const kind=r.invoice_need==='none'?'无需开票':r.invoice_kind||i?.kind||'未选'
   const record=invoices?
    [r.invoice_status,i.flags.join('、'),r.client,r.brand,s.order_no,s.line_id,kind,i.title.title,i.title.tax,
      r.sku,r.name_map?.ledger||s.goods_name,s.qty,yuan(r.supply_total),r.invoice_qty,yuan(r.net),
      receipt.in_no,receipt.incoming,receipt.in_qty,yuan(receipt.in_amount),receipt.in_diff_confirmed?'是':'',receipt.in_diff_reason,
      i.name,i.out_qty,yuan(i.amount),i.actor,i.day,i.note,
      a?.out_no,a?.kind,a?.name,a?.qty,yuan(a?.amount),a?.actor,a?.day]:
    [s.ordered_at.slice(0,10),s.order_no,s.line_id,label(s),r.client,r.brand,r.platform,s.sku,r.sku,(r.display?.modified&&r.display.name)||r.name_map?.ledger||s.goods_name,s.qty,yuan(s.sale_cents),r.price_source,
     yuan(r.supply),yuan(r.sale),yuan(r.supply_total),yuan(r.gross),yuan(r.bps),yuan(r.fee),yuan(r.freight),yuan(r.packing),yuan(r.other),
     yuan(r.refund),yuan(r.net),r.in_qty,r.out_qty,r.pending,r.tickets.map(t=>[t.day,t.kind,t.state,t.qty+'件',yuan(t.refund),t.carrier,t.tracking,t.replacement,t.reference,t.note].join(' ')).join(' | '),r.note,
     kind,r.invoice_qty,r.invoice_status]
   record.push(r.reviewed_today?'历史原单凭据复核':'吉客云同步核对',r.reviewed_today?r.last_check?.day:'')
   record.push(...detail('in',receipt?.in_no),...detail('out',a?.out_no),r.receivable?.bill||'')
   if(!invoices){
     const c=r.collection
     record.push(c?.status||(r.receivable?'待复核':'未核定'),c?.due||'',c?.owner||'',
       yuan(c?.gross_received),yuan(c?.returned),yuan(c?.received),yuan(c?.balance),yuan(c?.excess),c?.issue||'')
   }
   if(invoices){
     const credits=i.credits||[]
     const adjustments=list=>list.map(c=>c.credit_no+' 冲减 '+yuan(c.amount)+' 元 / '+c.qty+' 件').join('、')
     record.push(i.handoff?.reference,i.handoff?.actor,i.handoff?.day,adjustments(credits),
       credits.map(c=>c.credit_no+' '+detail('credit',c.credit_no)[1]).join('、'),
       yuan(i.effective?.amount??a?.amount), i.effective?.qty??a?.qty,
       (r.invoice_history||[]).map(h=>[h.day,h.kind,h.issued?.out_no??(h.withdrawn?'已撤回':'原申请'),
         yuan(h.amount),adjustments(h.credits||[])].join(' ')).join(' | '))
   }
   record.push(r.closed?'已关账':'未关账',r.has_adjustment?'本行为原月金额，请另核跨期调整单':'',
     r.group_match?.code||'',r.group_match?.status||'',r.expected_return,r.verified_return,r.unverified_return,r.intercepted)
   const m=i?.name_map||r.name_map
   record.push(s.goods_name,saved?.supplier||m?.supplier,receipt?.incoming||m?.incoming,m?.product.name,m?.ledger||s.goods_name,i?.name||m?.outgoing,m?.product.spec,m?.actor)
   if(!invoices)record.push(receipt?.in_qty,yuan(receipt?.in_amount),receipt?.in_diff_reason)
   const face=receipt?.in_face,approval=face||(receipt?.in_diff_confirmed?receipt:null)
   record.push(receipt?.receipt_qty,receipt?.receipt_ref,Number.isSafeInteger(receipt?.in_amount)?yuan(receipt.in_amount-r.supply_total):'',
      yuan(face?.amount),face?.reason,approval?.actor,approval?.day)
   if(!invoices)record.push(receipt?.in_no)
   record.push(saved?.actor,saved?.day,saved?.reason,saved?.correction_reason)
   if(extended)record.push(s.web_order_no,r.display?.name||s.goods_name,r.display?.spec||s.spec,r.display?.barcode||s.barcode)
   records.push(record)
 }
 return records
}

export function csvCell(v){
 let x=String(v??'')
 if(/^\s*[=+@\-＝＋＠－]/u.test(x)||/^\d{12,}$|^0\d+$/u.test(x))x="'"+x
 return '"'+x.replaceAll('"','""')+'"'
}
