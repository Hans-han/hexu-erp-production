// Only stable module names go in the URL. Account filters and order lines stay in memory.
const paths={
  structure:'structure', exceptions:'exceptions','auto-review':'auto-review',
  distribution:'distribution-customers',my_clients:'my-clients',my_quotes:'my-quotes',repurchase:'repurchase',sales_follow:'sales-follow',my_products:'sales-products',crosscheck:'sales-check',archive:'materials',names:'invoice-names',staff:'staff',settings:'settings',helper:'assistant',model:'ai-settings',
  feishu:'feishu','feishu-setup':'feishu-setup',contracts:'rebate-contracts',products:'product-library'
}
const deskParents={'sales-desk':'trade','ad-monitor':'ads','collection-desk':'finance'}
export function pageFromHash(hash){
  return Object.keys(paths).find(page=>hash==='#'+paths[page])
}
export function pageURL(route){
  if(route.page==='finance')return '/#'+({receive:'settlements',pay:'payables',funds:'advances'}[route.view]||'finance')
  if(route.page==='desk'&&route.work?.name==='collection-desk'&&!route.work.initialBill&&!route.work.client&&!route.work.account){
    if(route.work.initial==='candidates')return '/#receivables'
    if(route.work.initial==='unpaid')return '/#unpaid'
    if(!route.work.initial)return '/#collections'
  }
  if(route.page==='desk'&&route.work?.name==='sales-desk'&&!route.work.order&&route.work.initial==='pool')return '/#invoice-pool'
  if(route.page==='ads'&&route.view==='accounts'&&!route.client)return '/#ads'
  if(route.page==='trade'&&['pricing','alignment','maintenance','performance','orders','wms'].includes(route.view))return '/#'+route.view
  if(route.page==='desk'&&route.work?.name==='sales-desk'&&route.work.initial==='bulk')return '/#tax-export'
  const key=Object.hasOwn(paths,route.page)?paths[route.page]:null
  return key?'/#'+key:'/'
}
export function pageOwner(route){
  if(route.page==='desk')return deskParents[route.work?.name]
  if(route.page==='products')return 'trade'
  if(route.page==='contracts'||route.page==='feishu-setup')return 'settings'
  if(route.page==='model')return 'helper'
  return route.page
}
export function isWorkspacePage(page){
  return page==='desk'||(page!=='names'&&Object.hasOwn(paths,page))
}
