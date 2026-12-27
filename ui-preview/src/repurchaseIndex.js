export function indexReminders(list,today){
 const all=[]
 for(const customer of list)for(const product of customer.products){
  const p={...product,customer}
  p.phase=p.task&&!p.task.done?'已安排':p.task?.done&&p.task.note?.startsWith('回访复购需求')?'已跟进':!p.due?'记录不足':p.due<=today?'待回访':'即将复购'
  p.searchText=[customer.name,p.sku,p.goods_name,p.spec].join('\0').toLowerCase()
  all.push(p)
 }
 all.sort((a,b)=>(a.due||'9999').localeCompare(b.due||'9999'))
 const groups={'全部':all}
 for(const p of all)(groups[p.phase]??=[]).push(p)
 return groups
}
