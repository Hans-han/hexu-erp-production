import {features,findFeature,isPublishedFeature,moduleRoute} from './localModules.js'
import {canVisit} from './moduleAccess.js'

export const salesDesk=(initial,stage)=>({page:'desk',work:{name:'sales-desk',initial,stage}})
const funds=initial=>({page:'desk',work:{name:'collection-desk',initial}})
const trade=view=>({page:'trade',view})
const finance=view=>({page:'finance',view})
export const core=[
 ['经营与广告',[
   ['经营工作台',{page:'home'}],['广告账户',{page:'ads',view:'accounts'}],['客户与广告',{page:'ads'}],
   ['品牌日耗',{page:'ads',view:'brands'}],['广告监控',{desk:'ad-monitor'}],['返点合同',{page:'contracts'}]]],
 ['订单与仓库',[
   ['销售单',trade('orders')],['订单校对',{page:'crosscheck'}],['开团管理',trade('groups')],
   ['商品与库存',trade('stock')],['物流工作台',trade('wms')],['销售业绩',trade('performance')]]],
 ['核价与资料',[
   ['核价与进项',trade('pricing')],['商品品名映射',{page:'names'}],['资料维护',trade('maintenance')],
   ['开票品名对应',trade('alignment')],['产品资料库',{page:'products'}],['资料空间',{page:'archive'}]]],
 ['开票与收款',[
   ['财务总览',finance('summary')],['开票池',salesDesk('pool')],['批量开票',salesDesk('bulk')],
   ['应收确认',funds('candidates')],['催款与核销',funds('unpaid')],['回款管理',funds()],
   ['客户应收',finance('receive')],['品牌应付',finance('pay')],['客户资金',finance('funds')]]],
 ['助手与管理',[
   ['业务助手',{page:'helper'}],['模型设置',{page:'model'}],['飞书日报',{page:'feishu'}],
   ['账号管理',{page:'staff'}],['系统设置',{page:'settings'}]]]
]
export function catalogue(session,hidden=[],ready=true){
 const main=core.flatMap(([title,items])=>items.filter(([,route])=>canVisit(session,route)).map(([label,route])=>({title,label,route,status:'入口'})))
 if(!canVisit(session,{page:'structure'}))return []
 return main.concat(features.map(({id,label,title,group})=>{
   const route=moduleRoute(id)
   const merged=route.view!==id
   const published=merged||isPublishedFeature(id)
   const off=hidden.includes(route.view)
   const status=!published?'未独立开放':!ready?'设置待读取':off?'已停用':merged?'并入'+(findFeature(route.view)?.label||'销售业绩'):'可进入'
   return {id,label,title:'扩展 · '+title,group,status,merged,
     route:published&&ready&&!off&&canVisit(session,route)?route:null}
 }))
}
export function filterRows(rows,q){
 const term=q.trim().toLowerCase()
 return rows.filter(r=>[r.title,r.group,r.label,r.status].join(' ').toLowerCase().includes(term))
}
