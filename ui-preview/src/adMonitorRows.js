export const splitColumns=[
  ['standard_cents','标准推广'],['standard_grant_cents','标准赠款'],['standard_non_grant_cents','标准非赠款'],
  ['total_cents','全域推广'],['grant_cents','全域赠款'],['non_grant_cents','全域非赠款'],
  ['promotion_cents','推广总消耗'],['first_cents','首发素材消耗'],['first_bps','首发占比'],
  ['quality_cents','优质素材消耗'],['quality_bps','优质占比'],['overlap_cents','双标签消耗'],
  ['bill_non_grant_mf','商务流水非赠款'],['bill_grant_mf','商务流水赠款']
]
export function splitWarnings(row,monitor,end){
  const messages={sum_mismatch:'全域赠款与非赠款之和不等于源表总额',
    daily_mismatch:'全域分项与对应日期日报不一致',incomplete:'全域分项不完整'}
  const match=([day])=>!monitor||day===end
  return [...Object.entries(row.split_issues||{}).filter(match).map(([day,issue])=>day+' '+messages[issue]),
    ...Object.entries(row.standard_issues||{}).filter(match).map(([day])=>day+' 标准推广分项或合计待核')].join('、')
}
export function decimal(n,digits=2){
  if(!Number.isSafeInteger(n))return ''
  const s=String(Math.abs(n)).padStart(digits+1,'0')
  return (n<0?'-':'')+s.slice(0,-digits)+'.'+s.slice(-digits)
}
// A scoped list fixes both account and owner. The period may predate a
// transfer entirely, so a false 'changed' flag alone does not certify ownership.
export function scopeReport(rows,{scopeIds,scopeOwners,companyId,client,account}){
  const allowed=scopeIds&&new Set(scopeIds)
  const owners=scopeOwners&&new Map(scopeOwners)
  const scoped=rows.filter(r=>(!allowed||allowed.has(r.account_id))&&(!account||r.account_id===account))
  const selected=scoped.filter(r=>{
    if(owners&&(!owners.has(r.account_id)||owners.get(r.account_id)!==r.company_id))return false
    return companyId?r.company_id===companyId:!client||r.customer===client
  })
  const verified=owners||companyId||client?selected.filter(r=>!r.changed&&!r.mismatch):selected
  return {rows:verified,excluded:(allowed||account?scoped:selected).length-verified.length,
    unmatched:allowed?Math.max(0,allowed.size-scoped.length):0}
}
export function filteredRows(rows,client,account,q,status){
  const text=q.trim().toLowerCase()
  return rows.filter(r=>
    (!account||r.account_id===account)&&
    (!client||(r.customer===client&&!r.changed&&!r.mismatch))&&
    (!text||[r.mismatch?'归属待核':r.changed?'归属变更':r.customer,r.account_id,r.name].some(v=>v.toLowerCase().includes(text)))&&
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
export function monthlyCSV(customer,scope,days,accounts,byAccount,daily,total,pending=()=>false){
  // Mirror the page's ownership-aware totals. A row with incomplete scope
  // must not become a partial total by summing the visible account cells.
  const values=days.map(day=>{
    const amount=pending(day)?null:daily(day)
    return [customer,scope,day,...accounts.map(a=>decimal(byAccount(a,day))),
      decimal(amount),pending(day)?'归属待核':amount==null?'缺报或归属变化':'已报']
  })
  const head=['客户','核对范围','业务日期',...accounts.map(a=>a.name+' · '+a.id+'（元）'),'全域消耗（元）','数据说明']
  const held=days.some(pending)
  const foot=[customer,scope,'本月累计',...accounts.map(()=>''),held?'':decimal(total),
    held?'存在归属待核日期，暂不汇总':total==null?'覆盖不完整，未按零补齐':'仅供核对，未月结']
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
  const columns=['观察日','起','止','千川账户 ID','账户名称','客户','归属核对','归属待核日期','其中待核全域消耗','已报天数','缺报日期','全域已报小计','完整期间全域消耗',
    ...(monitor?['昨日全域','前日全域','昨日减前日','全域七日日均','两日预警线','单户余额','余额采集时间','余额依据','状态',
      '方舟账户竞价可用余额（仅参考）','方舟采集时间','昨日全域拆分来源']:[]),
    ...splitColumns.map(([,name])=>(monitor?'昨日':'期间')+name),'未采用的推广源表分项']
  const values=rows.map(r=>{
    const details=monitor?r.latest:r
    return [day,s.start,s.end,"'"+r.account_id,r.name,r.mismatch?'归属待核':r.changed?'归属变更':r.customer,
      r.mismatch?'存在冲突':r.changed?'期间归属变更':'',(r.pending_days||[]).join(' '),decimal(r.pending_cents),r.reported_days,r.missing.join(' '),
      decimal(r.known_cents),decimal(r.total_cents),
      ...(monitor?[decimal(r.yesterday_cents),decimal(r.previous_cents),decimal(r.diff_cents),decimal(r.avg_cents),
        decimal(r.threshold_cents),decimal(r.balance_cents),r.observed_at,r.balance_source,r.status,
        decimal(details.bid_balance_cents),details.monitor_observed_at,details.grant_source]:[]),
      ...splitColumns.map(([key])=>key.endsWith('_bps')?percent(details[key]):decimal(details[key],key.endsWith('_mf')?5:2)),splitWarnings(r,monitor,s.end)]
  })
  return '\uFEFF'+[columns,...values].map(row=>row.map(cell).join(',')).join('\r\n')
}

const valid=v=>Number.isSafeInteger(v)&&v>=0
export const percent=bps=>valid(bps)?decimal(bps)+'%':''
function sum(values){
  if(!values.length||!values.every(valid))return null
  const result=values.reduce((a,b)=>a+b,0)
  return valid(result)?result:null
}
function share(amount,total){
  if(!valid(amount)||!valid(total)||!total||amount>total)return null
  const base=BigInt(total)
  return Number((BigInt(amount)*10000n+base/2n)/base)
}

// Each row has a separate pair of grant and non-grant values for each promotion type.
export function spendSplit(rows,latest=false,standard=false){
  let grant=0,paid=0,count=0
  for(const row of rows){
    const d=latest?row?.latest:row
    const [g,p,t]=standard?[d?.standard_grant_cents,d?.standard_non_grant_cents,d?.standard_cents]:
      [d?.grant_cents,d?.non_grant_cents,d?.total_cents]
    if(![g,p,t].every(valid)||g+p!==t)continue
    grant+=g;paid+=p;count++
  }
  const ok=count>0&&Number.isSafeInteger(grant+paid)
  return {grant:ok?grant:null,paid:ok?paid:null,count}
}

export function spendSummary(entries){
  function channel(standard){
    const total=sum(entries.map(d=>standard?d?.standard_cents:d?.total_cents))
    const pair=spendSplit(entries,false,standard)
    return pair.count===entries.length?{...pair,total}:{count:pair.count,total,grant:null,paid:null}
  }
  const full=channel(false),standard=channel(true),amount=sum([full.total,standard.total])
  const scope=entries.every(d=>valid(d?.promotion_cents)&&d.promotion_cents===sum([d.total_cents,d.standard_cents]))
  const tag=key=>scope?sum(entries.map(d=>valid(d[key])&&d[key]<=d.promotion_cents?d[key]:null)):null
  const first=tag('first_cents'),quality=tag('quality_cents')
  const overlap=first!=null&&quality!=null?sum(entries.map(d=>
    valid(d.overlap_cents)&&d.overlap_cents<=Math.min(d.first_cents,d.quality_cents)&&
    d.first_cents-d.overlap_cents<=d.promotion_cents-d.quality_cents?d.overlap_cents:null)):null
  const coverage=entries.filter(d=>valid(d?.standard_cents)&&valid(d.total_cents)).length
  return {standard,full,amount,coverage,overlap,first,quality,firstBps:share(first,amount),qualityBps:share(quality,amount),
    fullFirst:sum(entries.map(d=>d?.full_first_cents)),fullQuality:sum(entries.map(d=>d?.full_quality_cents))}
}

export function selectedDetails(row,isToday){
  return isToday?row?.today:row?.latest
}

// Use a single reconciliation path for the directory, cards and rankings.
// Comparing only the aggregate would allow equal and opposite mismatches.
export function checkedSpend(account,index,company,expected,isToday){
  const row=index?.get(account.id),d=selectedDetails(row,isToday)
  if(!valid(expected)||!d||row.account_id!==account.id||
    (isToday?d.company_id:row.company_id)!==company||account.mismatch||
    d.owner_mismatch||d.total_cents!==expected)return null
  if(d.standard_split_issue||
     (d.promotion_cents!=null&&d.promotion_cents!==sum([d.standard_cents,d.total_cents])))
    return {total_cents:d.total_cents,grant_cents:d.grant_cents,non_grant_cents:d.non_grant_cents}
  return d
}
export function directorySpend(accounts,index,company,amount,isToday,read){
  const entries=accounts.map(a=>checkedSpend(a,index,company,read(a.id),isToday))
  const result=spendSummary(entries)
  return result.full.total!=null&&result.full.total===amount?result:null
}
