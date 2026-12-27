// Personal tasks are references to source orders, never copies of a shipping label.
export const actions=['核对订单','检查库存','跟进售后','核对物流','核对平台']
export const priority=['常规','优先','紧急']
export const ruleFields=['status','warehouse','order_from','order_to']
export const isPlan=feature=>['运营计划','运营待办'].includes(feature)
export const today=()=>new Intl.DateTimeFormat('sv-SE',{timeZone:'Asia/Shanghai'}).format(new Date())
export const ruleFilters=r=>Object.fromEntries(ruleFields.map(k=>[k,r[k]||'']))
export const sameRule=(a,b)=>a.action===b.action&&ruleFields.every(k=>(a[k]||'')===(b[k]||''))
export const applies=(r,item)=>r.source_ref?r.source_ref===item?.source_ref:!['订单标发','自发货管理','订单管理'].includes(r.feature)

export function personalRecord(feature,row,values,previous){
  const current=row&&previous&&!applies(previous,row)?{id:previous.id}:previous
  const code=String(row?.key??current?.code??crypto.randomUUID())
  const id=previous?.id||feature+'-'+code+'-'
  const draft={...current,id,feature,code,...values}
  if(isPlan(feature)&&current?.done&&current.day!==draft.day)draft.done=false
  if(feature==='订单标发'&&draft.action!=='标发预检完成')delete draft.evidence
  const goods=row?.goods_name||row?.items?.[0]?.goods_name
  if(goods)draft.goods_name=String(goods).slice(0,500)
  if(row?.sku)draft.sku=String(row.sku)
  if(row?.order_no&&feature!=='产品管理'){
    draft.order_no=String(row.order_no)
    if(row.source_ref&&feature!=='平台订单')draft.source_ref=row.source_ref
  }
  return draft
}

export function ruleTasks(rule,rows,drafts,day,level){
  const ids=new Set(drafts.map(r=>r.id))
  const orders=new Set(drafts.filter(r=>r.feature==='运营待办'&&r.rule_id===rule.id).map(r=>r.order_no))
  const tasks=[]
  for(const row of rows){
    if(!row.key||!row.order_no||!row.source_ref||!row.ordered_at)continue
    const date=row.ordered_at.slice(0,10)
    if((rule.status&&rule.status!==row.status)||(rule.warehouse&&rule.warehouse!==row.warehouse)
       ||(rule.order_from&&date<rule.order_from)||(rule.order_to&&date>rule.order_to))continue
    const id='rule-task-'+rule.id+'-'+row.key
    if(ids.has(id)||orders.has(row.order_no))continue
    orders.add(row.order_no)
    ids.add(id)
    tasks.push(personalRecord('运营待办',row,{id,day,priority:level,title:rule.action,action:rule.action,rule_id:rule.id}))
  }
  return tasks
}

export function taskView(drafts,mode,q,day){
  const term=q.trim().toLowerCase()
  const found=drafts.filter(r=>(mode==='all'||(mode==='done'?r.done:!r.done&&
    (mode==='open'||(mode==='late'?r.day<day:r.day===day))))&&
    [r.order_no,r.goods_name,r.title,r.note,r.action].join(' ').toLowerCase().includes(term))
  return found.sort((a,b)=>Number(!!a.done)-Number(!!b.done)||
    String(a.day).localeCompare(String(b.day))||priority.indexOf(b.priority)-priority.indexOf(a.priority))
}
