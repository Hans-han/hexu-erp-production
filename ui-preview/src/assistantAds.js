import {checkedSpend,spendSummary} from './adMonitorRows.js'
import {completeSum} from './adRunway.js'

export function rankClients(rows,index,today,query){
 const groups=new Map()
 for(const a of rows){
  if(a.mismatch||!a.client?.id||query.customer&&a.client.name!==query.customer)continue
  const id=a.client.id
  if(!groups.has(id))groups.set(id,{id,name:a.client.name,parts:[]})
  const detail=checkedSpend(a,index,id,a.cost,today)
  groups.get(id).parts.push({a,detail})
 }
 const all=[...groups.values()].map(c=>{
  const amounts=spendSummary(c.parts.map(p=>p.detail))
  return {...c,...amounts,reported:completeSum(c.parts.map(p=>p.a.cost)),
   grant:completeSum([amounts.full.grant,amounts.standard.grant]),paid:completeSum([amounts.full.paid,amounts.standard.paid])}
 })
 const eligible=all.filter(c=>c.amount!=null&&(query.cents===null||c.amount>query.cents))
 const ranked=eligible.sort((a,b)=>b.amount-a.amount||a.id.localeCompare(b.id)).slice(0,query.limit)
 return {ranked,all,unverified:all.filter(c=>c.amount==null),matched:eligible.length}
}
