import {timestamp} from './rebateMath.js'

const flag=value=>value===true||value===false||value===null
const validDay=day=>Number.isFinite(timestamp(day))&&!day.startsWith('0000')
const id=value=>typeof value==='string'&&/^\d{1,32}$/.test(value)

const validName=value=>typeof value==='string'&&value.trim()!==''&&value.length<=480&&
  !/[\u0000-\u001f\u007f\u2028\u2029]/.test(value)&&Array.from(value).length<=240

export function materialDays(snapshot,day){
  if(snapshot?.day!==day||!['ready','missing'].includes(snapshot.state)||!Array.isArray(snapshot.available_days))return []
  return [...new Set(snapshot.available_days.filter(validDay))].sort().reverse()
}

// One video may be reported for several accounts with one joint amount.
// Keep that row intact even when a search matches one member. This does not cover
// every account or every promotion type. Never use it as an ad spend input.
export function materialList(snapshot,day,accounts){
  if(snapshot?.state!=='ready'||snapshot.day!==day||snapshot.scope!=='fangzhou_video_library'||
     !Array.isArray(snapshot.rows))return null
  const owners=new Map(accounts.filter(a=>!a.mismatch).map(a=>[a.id,a]))
  const keys=new Set(),accountIds=new Set(),items=[]
  let overlaps=0,overlapCents=0
  const counts={first:0,quality:0},amounts={first:0,quality:0}
  for(const r of snapshot.rows){
    if(typeof r?.account_id!=='string'||!id(r.material_id)||!flag(r.first)||!flag(r.quality)||
      !(r.first||r.quality)||!Number.isSafeInteger(r.cost_cents)||r.cost_cents<0)return null
    const ids=r.account_id.split(',')
    if(!ids.every(id)||ids.some((v,i)=>i>0&&v<=ids[i-1])||('name' in r&&!validName(r.name)))return null
    for(const member of ids){
      const key=member+':'+r.material_id
      if(keys.has(key))return null
      keys.add(key)
      accountIds.add(member)
    }
    const key=r.account_id+':'+r.material_id
    if(r.first&&r.quality){overlaps++;overlapCents+=r.cost_cents}
    for(const tag of ['first','quality'])if(r[tag]){
      counts[tag]++
      amounts[tag]+=r.cost_cents
    }
    const members=ids.map(id=>({id,account:owners.get(id)}))
    items.push({...r,key,members,account:members.length===1?members[0].account:undefined})
  }
  for(const tag of ['first','quality']){
    if(counts[tag]!==snapshot[tag+'_rows']||!Number.isSafeInteger(amounts[tag])||
       amounts[tag]!==snapshot[tag+'_cents'])return null
  }
  if(accountIds.size!==snapshot.accounts||overlapCents!==snapshot.overlap_cents||
     (snapshot.overlap_rows!=null&&overlaps!==snapshot.overlap_rows))return null
  return items.sort((a,b)=>b.cost_cents-a.cost_cents)
}

export function materialMatches(items,metric,query,both,positive=false){
  const q=query.trim().toLowerCase()
  return items.filter(r=>r[metric]===true&&(!positive||r.cost_cents>0)&&(!both||r.first===true&&r.quality===true)&&
    (!q||r.material_id.includes(q)||r.name?.toLowerCase().includes(q)||r.members.some(({id,account})=>
      id.includes(q)||account?.name?.toLowerCase().includes(q)||account?.client?.name?.toLowerCase().includes(q))))
}
