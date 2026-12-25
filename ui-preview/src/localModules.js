// Only module codes can appear in the URL or the local navigation preference.
export const sections=[
 ['operations','销售与运营',[
  ['产品资料',[['catalog','产品管理'],['materials-bind','绑定产品辅料管理']]],
  ['销售订单',[['platform-orders','平台订单'],['after-orders','售后订单']]],
  ['备货建议',[['restock','补货建议'],['restock-all','全平台补货建议']]],
  ['自发货管理',[['dispatch','自发货管理'],['order-center','订单管理'],['order-rules','订单规则'],['dispatch-label','订单标发']]],
  ['工作安排',[['ops-plan','运营计划'],['ops-tasks','运营待办']]]]],
 ['accounts','财务',[
  ['往来管理',[['inbox','进款池'],['incoming','进款单'],['receipts','收款单'],['ledger','往来流水'],['settle','财务结算']]],
  ['财务核对',[['match','订单对账'],['ad-invoices','广告发票结算中心']]],
  ['财务报告',[['profit','利润报表'],['results','业绩报表'],['expenses','费用管理'],['ar-report','应收报告']]]]],
 ['analytics','统计',[
  ['资金管理',[['fund-board','资金一盘表'],['fund-report','资金报表']]],
  ['报表管理',[['templates','报表模板'],['indicators','自定义指标']]],
  ['销售分析',[['festival','节日大屏'],['dashboard','销售看板'],['analysis','销售仪盘表'],['volume','销售销量统计'],['product-metrics','产品表现']]]]]
]
export const features=sections.flatMap(([section,title,groups])=>groups.flatMap(([group,links])=>links.map(([id,label])=>({section,title,group,id,label}))))
// Keep legacy routes and saved preferences, but don't advertise unfinished or duplicate workflows.
const readyOperations=new Set(['catalog','platform-orders'])
const merged=Object.freeze({
 dashboard:'analysis',volume:'analysis','product-metrics':'analysis',festival:'analysis',
 templates:'analysis',indicators:'analysis','fund-board':'fund-report',results:'performance',
})
const canonical=id=>Object.hasOwn(merged,id)?merged[id]:id
export const publishedFeatures=features.filter(f=>canonical(f.id)===f.id&&(f.section!=='operations'||readyOperations.has(f.id)))
const publishedIds=new Set(publishedFeatures.map(f=>f.id))
export const isPublishedFeature=id=>publishedIds.has(id)
export const findFeature=id=>features.find(f=>f.id===id||f.label===id)
export const featureKeywords=f=>[f.title,f.group,f.label,...(f.id==='analysis'?['销售分析']:[]),...features.filter(old=>old.id!==f.id&&canonical(old.id)===f.id).map(old=>old.label)].join(' ')
export function moduleRoute(id){
 const view=canonical(findFeature(id)?.id)
 return view==='performance'?{page:'trade',view}:{page:'suite',view}
}
