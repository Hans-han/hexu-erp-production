// The Jackyun sales number is an exact match. A shop order number cannot establish an AR link.
const stamp = v => typeof v==='string' && /^\d{4}-\d\d-\d\d \d\d:\d\d:\d\d$/.test(v)
const count = v => Number.isSafeInteger(v) && v>=0 && v<=4000
const number = v => typeof v==='string' && !!v && v===v.trim() && v.length<=120 && !/[,，;；[\]\p{C}]/u.test(v)
export const settlementFailures = {
  expired:'采集授权截止时间已过，请核对续期情况。',
  budget:'本轮查询额度不足，未发布不完整的结算记录。',
  coverage_lost:'本次查询缺少上次同一期间的结算单，已保留原记录。',
  upstream:'吉客云查询未成功，请核对接口订阅及同步记录。',
  validation:'结算数据校验失败，请核对公司、币种和分页是否完整。'
}

export function settlementURL(order,offset) {
  if ((order && !number(order)) || !count(offset)) throw Error('销售单号或分页无效')
  const params = new URLSearchParams({source:'jackyun',view:'settlement',offset:String(offset)})
  if (order) params.set('order_no',order)
  return '/api/trade/orders?'+params
}

export function settlementPage(data,order,offset) {
  if (data?.source!=='jackyun'||data.view!=='settlement'||data.order_no!==(order||null)||
      data.offset!==offset||!Array.isArray(data.rows)||
      (data.sync_error!==null&&!Object.hasOwn(settlementFailures,data.sync_error))) throw Error()
  if (data.state==='unconfigured'||data.state==='error') {
    if (data.rows.length||data.total!==null||data.source_total!==null) throw Error()
    return data
  }
  const {rows,total,limit,source_total,unlinked_total}=data
  if (!['ready','stale'].includes(data.state)||(data.state==='ready'&&data.sync_error)||
      !count(total)||!count(source_total)||!count(unlinked_total)||unlinked_total>source_total||
      total>source_total||(!order&&total!==source_total)||!count(limit)||limit===0||
      typeof data.explicit_total!=='boolean'||!stamp(data.start)||!stamp(data.end)||data.start>data.end||
      rows.length!==Math.max(0,Math.min(limit,total-offset))||
      data.next_offset!==(offset+limit<total?offset+limit:null)) throw Error()
  const seen=new Set()
  for (const row of rows) {
    if (!number(row.settle_no)||seen.has(row.settle_no)||!Array.isArray(row.order_nos)||
        !row.order_nos.every(number)||(order&&!row.order_nos.includes(order))||
        !['待审核','已审核','已取消'].includes(row.status)||!stamp(row.created_at)||
        row.created_at<data.start||row.created_at>data.end||
        ![row.settled_at,row.audited_at,row.document_at].every(v=>v===null||stamp(v))||
        (row.amount_cents!==null&&(!Number.isSafeInteger(row.amount_cents)||Math.abs(row.amount_cents)>1e13))) throw Error()
    seen.add(row.settle_no)
  }
  return data
}
