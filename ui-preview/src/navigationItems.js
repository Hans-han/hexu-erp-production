// These lists rank the routes already authorized by LiveApp. They never
// create a destination and they never persist a user's module selection.
const primary=['home','ads','trade','finance','calibration','orders','collection','archive']
const sales=['home','orders','trade','my_clients','sales_follow','collection','my_products','performance','crosscheck','archive']
export function railItems(menu,current,role,limit){
  const byId=new Map(menu.map(item=>[item.id,item]))
  const ordered=(role==='sales'?sales:primary).map(id=>byId.get(id)).filter(Boolean)
  const main=ordered.slice(0,limit)
  const active=byId.get(current)
  // Keep the first four destinations stable. Promote the current tool into
  // the final slot rather than adding another row or a nested fly-out.
  if(active&&!main.includes(active)){
    if(main.length===limit)main.pop()
    main.push(active)
  }
  return main
}

const shortNames={'auto-review':'自动校对',ads:'广告',calibration:'校准',my_clients:'客户',my_products:'产品',
  sales_follow:'跟进',my_quotes:'报价',distribution:'分销客户',feishu:'飞书',more:'更多',operations:'运营'}
export function mobileLabel(item){
  return shortNames[item.id]||item.label
}

function section({r}){
  if(r.panel||r.page==='structure')return '模块管理'
  if(['settings','staff','archive','feishu','feishu-setup','helper'].includes(r.page))return '协作与设置'
  if(r.page==='ads'||r.pick||r.desk==='ad-monitor')return '客户与广告'
  if(r.page==='finance'||r.desk==='collection-desk'||r.desk==='sales-desk'&&r.initial&&r.initial!=='batch')return '财务与开票'
  if(r.page==='suite')return '运营与报表'
  if(r.page==='products'||['wms','stock'].includes(r.view))return '商品与库存'
  return '销售与订单'
}

// Only used when the user explicitly opens 功能 with an empty query.
// Searching keeps the existing ranking for accounts, SKUs and order IDs.
export function catalogOptions(options){
  const groups=new Map(['协作与设置','模块管理','销售与订单','客户与广告','财务与开票','商品与库存','运营与报表'].map(title=>[title,[]]))
  for(const option of options){
    const heading=section(option)
    groups.get(heading).push({...option,heading})
  }
  return [...groups.values()].flat()
}
