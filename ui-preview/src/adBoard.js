import {completeSum} from './adRunway.js'
import {checkedSpend,spendSummary,selectedDetails} from './adMonitorRows.js'
import {shift} from './rebateMath.js'

// Keep the filtered roster fixed. A missing day or a transfer must leave a
// gap in the chart, not silently reduce the set of accounts being compared.
function fullAmount(accounts,date,read){
  return completeSum(accounts.map(a=>a.mismatch?null:read(a.id,date)))
}

export function fullHistory(accounts,day,n,read){
  return Array.from({length:n},(_,i)=>{
    const date=shift(day,i+1-n),priorDate=shift(date,-n)
    return {date,priorDate,current:fullAmount(accounts,date,read),prior:fullAmount(accounts,priorDate,read)}
  })
}

// Never sum the unfiltered monitor report. Match each in-scope account to
// its own owner and full-promotion amount before combining either channel.
// An account last seen with this company may disappear entirely from a
// daily export. Its absence must not turn an account subtotal into a total.
export function incompleteRoster(company,day,read){
  return company.matches.length===company.accounts.length&&company.full.today==null&&
    company.matches.every(a=>Number.isSafeInteger(read(a.id,day)))
}

export function boardMetrics(accounts,day,index,isToday,read,absent=false){
  const entries=accounts.map(a=>checkedSpend(a,index,a.client.id,read(a.id,day),isToday))
  const split=spendSummary(absent?[...entries,null]:entries)
  const zeros=Object.fromEntries(['full','amount','grant','paid','first','quality','fullTotal','fullGrant',
    'fullPaid','fullFirst','fullQuality','standardTotal','standardGrant','standardPaid'].map(key=>[key,{known:0,subtotal:null}]))
  function add(key,value){
    if(!Number.isSafeInteger(value)||value<0)return
    const m=zeros[key]
    m.known++
    const total=m.subtotal===null&&m.known>1?NaN:(m.subtotal??0)+value
    m.subtotal=Number.isSafeInteger(total)?total:null
  }
  let fullExpected=0,combinedExpected=0
  accounts.forEach((a,i)=>{
    const full=a.mismatch?null:read(a.id,day)
    add('full',full)
    if(full!==0)fullExpected++
    const d=entries[i]
    if(!d){combinedExpected++;return}
    // Full-only tags from the reconciled account/day may remain valid even
    // when the standard channel makes the combined promotion total unusable.
    const source=selectedDetails(index?.get(a.id),isToday)
    for(const [key,field] of [['fullFirst','full_first_cents'],['fullQuality','full_quality_cents']]){
      const value=source?.[field]
      if(d.total_cents>0&&Number.isSafeInteger(value)&&value>=0&&value<=d.total_cents)add(key,value)
    }
    const m=spendSummary([d])
    add('amount',m.amount)
    add('grant',completeSum([m.full.grant,m.standard.grant]))
    add('paid',completeSum([m.full.paid,m.standard.paid]))
    if(m.amount!==0)combinedExpected++
    if(m.amount>0){add('first',m.first);add('quality',m.quality)}
    for(const channel of ['full','standard'])for(const [name,field] of [['Total','total'],['Grant','grant'],['Paid','paid']])
      add(channel+name,m[channel][field])
  })
  return {
    evidence:zeros,expected:accounts.length,fullExpected,combinedExpected,rosterGap:absent,received:entries.filter(Boolean).length,
    full:absent?null:fullAmount(accounts,day,read),amount:split.amount,
    grant:completeSum([split.standard.grant,split.full.grant]),
    paid:completeSum([split.standard.paid,split.full.paid]),
    first:split.first,quality:split.quality,split,
  }
}

export function rankedSpend(groups,metric){
  return groups.filter(g=>Number.isSafeInteger(g.metrics[metric])&&g.metrics[metric]>0)
    .sort((a,b)=>b.metrics[metric]-a.metrics[metric]).slice(0,5)
}
