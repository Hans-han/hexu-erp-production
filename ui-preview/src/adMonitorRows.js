export const splitColumns=[
  ['standard_cents','标准推广'],['standard_grant_cents','标准赠款'],['standard_non_grant_cents','标准非赠款'],
  ['non_grant_cents','全域非赠款'],['grant_cents','全域赠款'],
  ['bid_cents','竞价合计'],['bid_grant_cents','竞价赠款'],
  ['bill_non_grant_mf','商务流水非赠款'],['bill_grant_mf','商务流水赠款']
]
export function splitWarnings(row,monitor,end){
  const messages={sum_mismatch:'方舟昨日全域赠款与非赠款之和不等于源表总额',
    daily_mismatch:'方舟昨日全域总额与对应日期日报不一致',incomplete:'方舟昨日全域分项不完整'}
  return Object.entries(row.split_issues||{}).filter(([day])=>!monitor||day===end)
    .map(([day,issue])=>day+' '+messages[issue]).join('、')
}
export function decimal(n,digits=2){
  if(!Number.isSafeInteger(n))return ''
  const s=String(Math.abs(n)).padStart(digits+1,'0')
  return (n<0?'-':'')+s.slice(0,-digits)+'.'+s.slice(-digits)
}
export function filteredRows(rows,client,account,q,status){
  const text=q.trim().toLowerCase()
  return rows.filter(r=>
    (!account||r.account_id===account)&&
    (!client||(r.customer===client&&!r.changed))&&
    (!text||[r.customer,r.account_id,r.name].some(v=>v.toLowerCase().includes(text)))&&
    (!status||(status==='low'?r.alert===true:status==='pending'?r.alert===null:r.alert===false)))
}
export function nextDay(day){
  const d=new Date(day+'T00:00:00Z')
  d.setUTCDate(d.getUTCDate()+1)
  return d.toISOString().slice(0,10)
}
export function subtotal(rows,key){
  const known=rows.filter(r=>Number.isSafeInteger(r[key]))
  return known.length?known.reduce((s,r)=>s+r[key],0):null
}
export function cell(v){
  const s=String(v??'').replace(/[\r\n\t]/g,' ')
  return '"'+(/^\s*[+\-=@]/.test(s)?"'":"")+s.replace(/"/g,'""')+'"'
}
export function monthlyCSV(customer,scope,days,accounts,byAccount,daily,total){
  // Mirror the page's ownership-aware totals. A row with incomplete scope
  // must not become a partial total by summing the visible account cells.
  const values=days.map(day=>[customer,scope,day,...accounts.map(a=>decimal(byAccount(a,day))),
    decimal(daily(day)),daily(day)==null?'缺报或归属变化':'已报'])
  const head=['客户','核对范围','业务日期',...accounts.map(a=>a.name+' · '+a.id+'（元）'),'全域消耗（元）','数据说明']
  const foot=[customer,scope,'本月累计',...accounts.map(()=>''),decimal(total),
    total==null?'覆盖不完整，未按零补齐':'仅供核对，未月结']
  return '\uFEFF'+[head,...values,foot].map(row=>row.map(cell).join(',')).join('\r\n')
}
export function downloadCSV(text,filename){
  const url=URL.createObjectURL(new Blob([text],{type:'text/csv;charset=utf-8'}))
  const link=document.createElement('a')
  link.href=url
  link.download=filename
  link.click()
  setTimeout(()=>URL.revokeObjectURL(url),30000)
}
export function reportCSV(rows,s,day){
  const monitor=s.kind==='monitor'
  const columns=['观察日','起','止','千川账户 ID','账户名称','客户','归属核对','已报天数','缺报日期','全域已报小计','完整期间全域消耗',
    ...(monitor?['昨日全域','前日全域','昨日减前日','全域七日日均','两日预警线','单户余额','余额采集时间','余额依据','状态',
      '方舟账户竞价可用余额（仅参考）','方舟采集时间','昨日全域拆分来源']:[]),
    ...splitColumns.map(([,name])=>(monitor?'昨日':'期间')+name),'未采用的全域源表分项']
  const values=rows.map(r=>{
    const details=monitor?r.latest:r
    return [day,s.start,s.end,"'"+r.account_id,r.name,r.changed?'归属变更':r.customer,
      r.mismatch?'存在冲突':r.changed?'期间归属变更':'',r.reported_days,r.missing.join(' '),
      decimal(r.known_cents),decimal(r.total_cents),
      ...(monitor?[decimal(r.yesterday_cents),decimal(r.previous_cents),decimal(r.diff_cents),decimal(r.avg_cents),
        decimal(r.threshold_cents),decimal(r.balance_cents),r.observed_at,r.balance_source,r.status,
        decimal(details.bid_balance_cents),details.monitor_observed_at,details.grant_source]:[]),
      ...splitColumns.map(([key])=>decimal(details[key],key.endsWith('_mf')?5:2)),splitWarnings(r,monitor,s.end)]
  })
  return '\uFEFF'+[columns,...values].map(row=>row.map(cell).join(',')).join('\r\n')
}
