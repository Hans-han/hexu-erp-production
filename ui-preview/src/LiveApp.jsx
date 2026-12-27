import {GridScope} from './gridScope.js'
import {useLocalBook} from './localBook.js'
import SalesFollow from './SalesFollow.jsx'
import LocalSuite,{SuitePicker} from './LocalSuite.jsx'
import {publishedFeatures,findFeature,featureKeywords,moduleRoute} from './localModules.js'
import {IconLayoutSidebarLeftCollapse,IconLayoutSidebarLeftExpand,IconCalendarEvent,IconLayoutGrid,IconClipboardList} from '@tabler/icons-react'
import CollectionReminder from './CollectionReminder.jsx'
import {ArchiveContext,localArchiveAvailable} from './localArchiveApi.js'
import {IconFolder,IconAdjustmentsHorizontal} from '@tabler/icons-react'
import SyncRenewal from './SyncRenewal.jsx'
import {useHomeBalances,FinanceInbox} from './WorkQueue.jsx'
import DailyChecks from './DailyChecks.jsx'
import {canUseFinance,canVisit,hasModule,restrictedPreview,sharedAdmin,unifiedAdmin} from './moduleAccess.js'
import {deskLabels} from './deskLabels.js'
import {DeskHost} from './DeskHost.jsx'
import {isWorkspacePage,pageOwner,pageURL,pageFromHash} from './workspacePages.js'
import {onWorkspaceHistory} from './workspaceHistory.js'
import React,{useEffect,useEffectEvent,useLayoutEffect,useMemo,useRef,useState} from 'react'
import {IconBell,IconLayoutDashboard,IconUsers,IconPackages,IconReceipt,IconSearch,IconSettings,IconCalculator,IconBuildingWarehouse,IconDeviceDesktop,IconArrowRight,IconSpeakerphone,IconFileInvoice,IconArrowUpRight,IconSparkles,IconCalendarMonth,IconChartBar} from '@tabler/icons-react'
import {clients,FIRST_DAY,LAST_DAY,spend,selectAdsDay,accountList,accountsOn,nearestAssignment} from './liveModel.js'
import {Overview,clientRoute} from './LiveOverview.jsx'
import {searchChoice} from './searchChoice.js'
import {catalogOptions,mobileLabel,railItems} from './navigationItems.js'
import './navigation.css'
import {adTarget,nextScope} from './viewScope.js'
import {pullPlanSummary} from './liveFinance.js'
import {stockSummary} from './stockSummary.js'
import {useStockRefresh} from './StockRefresh.jsx'
import {stockView,hotCheckText} from './liveTrade.js'
import {stockName,stockSpec,stockUnit} from './stockDisplay.js'
import {ContractPanel} from './ContractPanel.jsx'
import {useRead,post,bindSession} from './liveApi.js'
import {Button,Tabs,Modal,Drawer,Close,DayPick,money,UpdateStatus,WorkspaceContext} from './ui.jsx'
import FeishuReadiness from './FeishuReadiness.jsx'
const EmployeeAssistant=React.lazy(()=>import('./EmployeeAssistant.jsx').then(m=>({default:m.EmployeeAssistant})))
import './shell.css'
const AutoReview=React.lazy(()=>import('./AutoReview.jsx'))
const Exceptions=React.lazy(()=>import('./ExceptionWorkbench.jsx'))
const SystemStructure=React.lazy(()=>import('./SystemStructure.jsx'))
const SalesClients=React.lazy(()=>import('./SalesClients.jsx'))
const DistributionPage=React.lazy(()=>import('./DistributionPage.jsx'))
const SalesCatalog=React.lazy(()=>import('./SalesCatalog.jsx'))
const Focus=React.lazy(()=>import('./Focus.jsx'))
const SalesWorkbench=React.lazy(()=>import('./SalesWorkbench.jsx'))
const LocalArchive=React.lazy(()=>import('./LocalArchive.jsx'))
const ProductLibrary=React.lazy(()=>import('./ProductLibrary.jsx'))
const Names=React.lazy(()=>import('./NameWorkspace.jsx'))
export const loadAdReports=()=>import('./Ads.jsx')
const AdReports=React.lazy(()=>loadAdReports().then(m=>({default:m.AdReports})))
const Trade=React.lazy(()=>import('./LiveTrade.jsx').then(m=>({default:m.LiveTrade})))
const Finance=React.lazy(()=>import('./LiveFinance.jsx').then(m=>({default:m.LiveFinance})))
const nav=[['home','工作台',IconLayoutDashboard],['ads','客户与广告',IconUsers],['trade','分销',IconPackages],['finance','财务',IconReceipt]]
const initial={page:'home'}
const stockAlerts={page:'trade',view:'stock',status:'alerts'}
const thresholdKey='hx.stock.filter'
function stockFilter(session,fromAlert,base){
 try{
  if(fromAlert){sessionStorage.removeItem(thresholdKey);return base}
  const saved=JSON.parse(sessionStorage.getItem(thresholdKey))
  if(session.preferenceScope&&saved?.scope===session.preferenceScope&&saved.base===base&&
     Number.isInteger(saved.value)&&saved.value>=0&&saved.value<=999999999)return saved.value
 }catch{/* Storage is optional. */}
 return base
}
const directoryDefault={q:'',activeOnly:false,open:[]}
const pages=[
 ['自动校对','我的异常 异常分配 送审 匹配率 订单派单',{page:'auto-review'}],
 ['异常工作台','缺项 财务送审 采购入库 报价 客户补齐',{page:'exceptions'}],
 ['分销客户关系','渠道 店铺 结算主体 协议价',{page:'distribution'}],
 ['订单校对','双单号 价差 核对',{page:'crosscheck'}],
 ['产品管理','商品 SKU',{page:'my_products'}],
 ['客户档案','我的客户',{page:'my_clients'}],
 ['销售报价单','客户价格',{page:'my_quotes'}],
 ['复购提醒','回购',{page:'repurchase'}],
 ['客户跟进','待办',{page:'sales_follow'}],
 ['工作台','经营概览 待办 作业看板',initial],
 ['客户清单','广告 客户与广告 代理经营',{page:'ads'}],
 ['投放账户','消耗与余额 日耗核对 千川 广告消耗 广告余额',{page:'ads',view:'accounts'}],
 ['开团管理','排期 认领 日历',{page:'trade',view:'groups'}],
 ['订单明细','销售 销售单 销售单开票',{page:'trade',view:'orders'}],
 ['物流工作台','WMS 仓储 发货 订单审核 物流状态 快递 运单 待审核 审核中',{page:'trade',view:'wms'}],
 ['开票品名对应','库存 原名 进项 销项 台账 自动匹配',{page:'trade',view:'alignment'}],
 ['客户核价与进项','校准维护 客户核价 进项票',{page:'trade',view:'pricing'}],
 ['销售业绩','实时业绩 昨日业绩 销售排名 品牌',{page:'trade',view:'performance'}],
 ['资料维护','商品名称 文件名 条码 规格',{page:'trade',view:'maintenance'}],
 ['商品与库存','商品资料 仓库 货号 分仓 库存管理 库存总表 查库存',{page:'trade',view:'stock'}],
 ['库存预警','库存告警',stockAlerts],
 ['合计为负','负库存',{page:'trade',view:'stock',status:'deficit'}],
 ['分仓为负','分仓异常',{page:'trade',view:'stock',status:'negative'}],
 ['客户应收','应收应付 台账 财务 逾期',{page:'finance',view:'receive'}],
 ['品牌应付','应付原单 品牌原单对账',{page:'finance',view:'pay'}],
 ['客户资金','预存 垫款回款',{page:'finance',view:'funds'}]
]
const Mark=()=> <span className="brand-mark" aria-hidden="true"><i/><i/><i/></span>
function localReports(session){
 return (session.full_suite||session.localContext==='acceptance')&&session.role==='admin'&&!session.ad_scoped&&session.modules==null
}
function localMaterials(session){
 return localReports(session)&&!session.full_suite&&session.desk_access?.includes('/api/ad-monitor')&&session.desk_access.includes('/api/sales-desk')
}
const SideAgent=React.memo(React.lazy(()=>import('./AgentPilot.jsx')))
function Finder({go,hidden,close,last,day,pick,adAccess,stock,session,tools,showPanel}){
 const [q,query]=useState(''),[cursor,select]=useState(null)
 const term=q.toLowerCase().trim().replace(/[\s，,]/g,'')
 let options=[]
 const [category,filter]=useState(tools?'功能':'全部'),[stable,settle]=useState(''),[composing,compose]=useState(false)
 const catalog=category==='功能'&&!term
 const orders=!pick&&canVisit(session,{page:'crosscheck'})
 const lookup=orders&&!composing&&['全部','订单'].includes(category)&&q.trim().length>=2&&q.trim().length<=80?q.trim():''
 useEffect(()=>{
   if(!lookup){settle('');return}
   const timer=setTimeout(()=>settle(lookup),250)
   return ()=>clearTimeout(timer)
 },[lookup])
 const path=lookup&&stable===lookup?'/api/sales-desk?'+new URLSearchParams({view:'crosscheck',filter:'全部',offset:0,q:lookup,brand:'',line:''}):''
 const matches=useRead(path)
 const tabs=['全部','功能',...(orders?['订单']:[]),...(adAccess?['客户与广告']:[])]
 function add(group,icon,label,detail,r,tag='',words=''){
  if(!canVisit(session,r))return
  if(!term||[label,group==='功能页面'?'':detail,words].join('').replace(/[\s，,]/g,'').toLowerCase().includes(term))options.push({group,icon,label,detail,r,tag:typeof tag==='function'?tag():tag})
 }
 const client=clients.find(c=>c.id===last?.client)
 const meta=client?client.name+(last.account?' · '+last.account.slice(-4):' · 全部账户'):'选择客户或账户'
 const target=view=>last?{...last,view}:{pick:view}
 if(adAccess&&category!=='功能'&&(term||pick)){
  clients.forEach(c=>add('客户合计',IconUsers,c.name,c.accounts.length+' 个账户',clientRoute(c,pick||'daily'),'全部账户',c.id))
  accountList.forEach(a=>add('投放账户',IconSpeakerphone,a.name,a.client.name+' · '+a.id,clientRoute(a.client,pick||'daily',a.id),()=>money(spend(a.id,day))))
 }
 const historyMatch=adAccess&&category!=='功能'&&/^\d+$/.test(term)&&!accountList.some(a=>a.id===term)
   ?nearestAssignment(day,'',term):null
 if(historyMatch){
  const {name,client,account,day:recordDay}=historyMatch
  options.unshift({group:'其他日期的投放账户',icon:IconCalendarMonth,label:name+' · '+recordDay,
    detail:account+' · 切换到有归属的日期',r:{page:'ads',client,account,view:pick||'daily'},date:recordDay,tag:'按该日查看'})
 }
 if(!pick){
  const sales=!!session.desk_access?.includes('/api/sales-desk')
  const finance=sales&&canUseFinance(session)&&!restrictedPreview(session)
  if(term||catalog){
   if(canVisit(session,{page:'structure'}))add('功能页面',IconLayoutGrid,'系统结构','业务流程、功能目录、数据来源和岗位权限',{page:'structure'},'打开','架构 模块 地图 全景')
   if((session.full_suite||session.localContext==='acceptance')&&session.role==='admin'&&finance&&session.desk_access?.includes('/api/collection-desk'))add('功能页面',IconReceipt,'财务总览','销售金额、应收和开票进度',{page:'finance'},'打开','回款 核销 对账')
   if(canVisit(session,{page:'suite'})){
    for(const [panel,label,icon] of [['all','全部模块',IconLayoutGrid],['operations','销售与运营',IconClipboardList],['analytics','统计',IconChartBar]])
      add('功能页面',icon,label,'按分组查找功能',{page:'suite',panel},'打开',panel==='all'?'模块管理 管理模块':'')
    for(const f of publishedFeatures)if(!hidden.includes(f.id))
      add('功能页面',IconLayoutGrid,f.label,f.group,moduleRoute(f.id),'打开',featureKeywords(f))
   }
   if(localMaterials(session))add('功能页面',IconChartBar,'素材明细','方舟视频素材库',{page:'ads',view:'materials'},'打开','首发 优质 千川 投放 素材 消耗')
   if(localReports(session))add('功能页面',IconChartBar,'品牌日耗','本机 Excel 原表',{page:'ads',view:'brands'},'打开','千川 广告 品牌消耗 日报 主体')
   if(localArchiveAvailable(session))add('功能页面',IconFolder,'资料空间','仅本机',{page:'archive'},'打开','附件 原件 文件 档案 凭证 发票')
   add('功能页面',IconSettings,'设置','账号与数据',{page:'settings'},'打开','同步记录 采集计划')
   add('功能页面',IconUsers,'账号管理','员工账号',{page:'staff'},'打开','员工账号 岗位 权限')
   add('功能页面',IconSparkles,'业务助手','',{page:'helper'},'打开','查数')
   add('功能页面',IconBuildingWarehouse,'商品档案','',{page:'products'},'打开','商品目录')
   if(finance&&session.desk_writes?.includes('/api/sales-desk')){
    add('功能页面',IconPackages,'商品品名映射','上传 Excel，将发票品名对应到吉客云库存',{page:'names'},'打开','品名校对 四方品名映射 进项品名 供方发票 上家发票 Excel映射 名称映射 商品对照表')
    add('功能页面',IconCalculator,'订单核价','批量核价与导入价表',{desk:'sales-desk',initial:'batch'},'打开','批量核价 核价 订单与价表')
    if(hasModule(session,'collection'))add('功能页面',IconFileInvoice,'银行流水核对','对账与开票 · 核对回款凭证',{desk:'sales-desk',initial:'report',bank:true},'打开','银行对账 流水核对 流水对账')
   }
   add('功能页面',IconReceipt,'未回款','查看可催收的应收单',{desk:'collection-desk',initial:'open'},'打开','未收款 催款 催收 欠款 回款跟进')
   add('功能页面',IconReceipt,'逾期应收','只看已逾期单据',{desk:'collection-desk',initial:'late'},'打开','逾期催款')
   if(hasModule(session,'feishu'))add('功能页面',IconCalendarMonth,sharedAdmin(session)?'个人飞书说明':catalog?'飞书日报':'我的飞书','绑定与日报订阅',{page:'feishu'},'打开','飞书日报 飞书绑定 飞书扫码 扫码绑定 订阅日报')
   if(session.role==='admin'&&hasModule(session,'feishu'))add('功能页面',IconCalendarMonth,'飞书应用接入与检查','配置飞书机器人',{page:'feishu-setup'},'打开','飞书机器人 飞书配置 飞书企业接入')
  }
  if(finance)
   add('功能页面',IconFileInvoice,'开票池','',{desk:'sales-desk',initial:'pool'},'打开','待审核 待开票 待回录 发票 财务审核 四方品名映射')
  if((term||catalog)&&finance&&session.desk_writes?.includes('/api/sales-desk'))
    add('功能页面',IconFileInvoice,'批量开票','选择已审核申请，导出税局开票表',{desk:'sales-desk',initial:'bulk'},'打开','批量开票 税务局 数电票 税局导入 电子税务局')
  for(const [desk,label,words] of [
    ['sales-desk',deskLabels(session).sales,'销售对账与开票 批量核价 调价审批 活动价 售后 退换货 供货价 平台手续费 运费 价格 统一售价 零售价 整票核对 普票 专票 票种 进项票 销项票 三方核对'],
    ['collection-desk',deskLabels(session).collection,'应收催收与核销 应收池 标签 收款核销 认领 跟进 多主体回款分账 账期 凭证'],
    ['ad-monitor','余额预警与报表','账户预警 赠款 周报 月报 消耗差额 日均消耗 广告余额 广告消耗']
  ])if(session.desk_access?.includes('/api/'+desk))add('功能页面',IconFileInvoice,label,'',{desk},'打开',words)
  if(adAccess){
  add('功能页面',IconCalculator,'返点试算',meta,target('rebate'),'核算','利润 政策')
  add('功能页面',IconChartBar,'日耗明细',meta,target('daily'),'查看','千川日耗核对')
  add('功能页面',IconCalendarMonth,'月度核对',meta,target('month'),'查看','月结 月账单')
  }
  for(const [label,words,r] of pages)if(adAccess||r.page!=='ads'&&(sales||r.view!=='orders'))add('功能页面',IconArrowUpRight,catalog&&r.view==='pricing'?'校准维护':label,'',r,'打开',words)
  if(term){
   if(finance&&q.trim().length<=95)add('单据查询',IconFileInvoice,'按销项票号查订单',q.trim(),{desk:'sales-desk',initial:'pool',keyword:'销项票号='+q.trim()},'查询')
   if(adAccess||sales)add('吉客云查询',IconFileInvoice,'搜索销售单',q.trim(),{page:'trade',view:'orders',q:q.trim()},'查询')
   add('吉客云查询',IconPackages,'查询物流',q.trim(),{page:'trade',view:'wms',q:q.trim()},'查询')
   add('吉客云查询',IconBuildingWarehouse,'搜索库存',q.trim(),{page:'trade',view:'stock',q:q.trim()},'查询')
  }
 }
 const rows=stock.data?.jackyun?.rows
 if(category!=='全部')options=options.filter(o=>category==='功能'?o.group==='功能页面':category==='客户与广告'?o.r.page==='ads'&&o.r.client:false)
 if(catalog)options=catalogOptions(options)
 const preferred=catalog?-1:category==='订单'?(path&&matches.data?.rows?.length?0:-1):historyMatch&&category!=='功能'?-1:searchChoice(options,q,Array.isArray(rows)?rows:[],adAccess)
 const [pending,waitForStock]=useState(false)
 if(path)for(const row of (matches.data?.rows||[]).slice(0,6)){
   options.push({group:'订单明细 · 最多显示 6 条',icon:IconClipboardList,label:row.goods_name||row.sku||row.order_no,
     detail:['吉客云 '+row.order_no,row.web_order_no&&'网店 '+row.web_order_no,row.sku].filter(Boolean).join(' · '),
     r:{page:'crosscheck',q:lookup,lineId:row.line_id},tag:'查看原单'})
 }
 const idx=cursor!=null&&cursor<options.length?cursor:preferred
 const ref=useRef(null)
 useEffect(()=>{ref.current?.querySelector('.chosen')?.scrollIntoView({block:'nearest'})},[idx,q])
 function choose(i){
  const item=options[i]
  if(item?.r.panel&&canVisit(session,item.r)){close();showPanel(item.r.panel);return}
  if(item)go(item.r,item.date)
 }
 useEffect(()=>{
  if(pending&&!stock.loading){
   waitForStock(false)
   if(options[preferred]?.r.view==='stock')choose(preferred)
  }
 },[pending,stock.loading,preferred])
 function key(e){
  if(e.nativeEvent.isComposing||e.keyCode===229)return
  if(e.key==='Escape'){e.preventDefault();close();return}
  if(!options.length)return
  if(e.key==='Enter'){
   e.preventDefault()
   if(idx<0&&stock.loading&&!historyMatch)waitForStock(true)
   else choose(idx)
  }
  if(['ArrowUp','ArrowDown'].includes(e.key)){
   e.preventDefault()
   waitForStock(false)
   const step=e.key==='ArrowUp'?-1:1
   const next=idx<0?(step===1?0:options.length-1):(idx+step+options.length)%options.length
   select(next)
   if(e.currentTarget===ref.current)ref.current.querySelectorAll('.option')[next]?.focus()
  }
 }
 return <Modal onClose={close} title={pick?"选择客户或账户":"全局搜索"}>
  <div className="query-top"><IconSearch size={21}/><input type="search" aria-label="全局搜索" value={q} aria-controls="search-results" aria-activedescendant={idx>=0?'result-'+idx:undefined} onCompositionStart={()=>compose(true)} onCompositionEnd={()=>compose(false)} onKeyDown={key} placeholder={pick?'选择客户或账户 · 输入名称或尾号':category==='功能'?'搜索授权功能，例如订单、报表或设置':orders?'搜索双单号、商品或功能':session.modules!=null?'搜索已授权功能':adAccess?'搜索客户、账户、订单、商品或功能':session.desk_access?.includes('/api/sales-desk')?'搜索订单、商品或功能':'搜索商品或功能'} onChange={e=>{query(e.target.value);select(null);waitForStock(false)}}/><Close onClick={close}/></div>
  {!pick&&<div className="hx-search-tabs">{tabs.map(tab=><button type="button" key={tab} aria-pressed={category===tab}
   onClick={e=>{filter(tab);select(null);waitForStock(false);e.currentTarget.parentElement.previousElementSibling.querySelector('input')?.focus()}}>{tab}</button>)}</div>}
  {term&&preferred<0&&options.length>0&&<div role="status" className="search-guide">
   {historyMatch?day+' 无此账户归属，请确认查询日期。':stock.loading?'正在核对库存货号，可直接选择查询方式。':'请点选查询方式，或用方向键选中后再按回车。'}
  </div>}
  <div id="search-results" className={catalog?"choices hx-catalog":"choices"} ref={ref} onKeyDown={key}>
   {options.map(({group,heading,icon:Icon,label,detail,r,tag},i)=><React.Fragment key={i}>{(heading||group)!==(options[i-1]?.heading||options[i-1]?.group)&&<div className="option-label">{heading||group}</div>}
    <button id={'result-'+i} className={'option '+(idx===i?'chosen':'')} onFocus={()=>{select(i);waitForStock(false)}} onClick={()=>choose(i)}><Icon size={catalog?16:19}/><span className="name">{label}{!catalog&&detail&&<small>{detail}</small>}</span>{!catalog&&<><span className="hint">{i===preferred&&r.view==='stock'&&q.trim()?'匹配货号或条码':tag}</span><IconArrowRight size={15}/></>}</button>
   </React.Fragment>)}
   {lookup&&(!path||matches.loading)?<p className="empty" role="status">正在查询授权订单…</p>:path&&matches.error?<p role="alert">订单查询失败 <button onClick={matches.retry}>重试</button></p>:category==='订单'&&!options.length?<p className="empty">{lookup?'没有匹配的授权订单。':'请输入 2 至 80 个字符，可查订单编号、网店单号或商品。'}</p>:!options.length&&<p className="empty">{pick?'暂无匹配的客户或账户。':category==='功能'?'没有匹配的授权功能。':'没有匹配项。试试账号尾号或商品名。'}</p>}
  </div>
  <div className="query-foot">↑ ↓ 选择　 ↵ 打开　 Esc 关闭</div>
 </Modal>
}

function job(session){
 if(session.localContext==='sample'&&session.role==='editor')return session.modules?'自定义业务权限':'全业务员工'
 return {admin:'管理员',sales:'销售',operations:'运营',finance:'财务',editor:'编辑'}[session.role]||
   (session.can_edit_groups?'开团编辑':'只读查询')
}

const StaffAdmin=React.lazy(()=>import('./StaffAdmin.jsx'))
function Preferences({session,close,open,shortcut=false}){
 const setupGuard=useRef(null)
 const [busy,setBusy]=useState(false),[failure,fail]=useState('')
 async function logout(){
  if(busy||setupGuard.current?.()===false)return
  setBusy(true)
  try{
   await post('/api/logout',{})
   bindSession(null)
   const dest=shortcut?'#feishu-setup':''
   history.replaceState(null,'','/'+dest)
   location.reload()
  }catch{
   setBusy(false)
   fail('未能确认退出，请检查网络并重新退出。')
  }
 }
 const {data,error,loading,retry}=useRead(!shortcut&&session.modules==null?'/api/integrations':'',{auto:true})
 if(shortcut)return <Drawer title="飞书应用接入" className="setup-page" canLeave={()=>!busy&&setupGuard.current?.()!==false} subtitle={session.username+' · '+job(session)} onClose={close}
   footer={<>{failure&&<span role="alert">{failure}</span>}<Button disabled={busy} onClick={logout}>切换账号</Button></>}>
    <FeishuReadiness guard={setupGuard} session={session} open={()=>open('feishu')}/>
 </Drawer>
 return <Drawer title="账号与数据" className="settings-page" canLeave={()=>!busy} subtitle={session.username+' · '+job(session)} onClose={close}
   footer={<>{failure&&<span role="alert">{failure}</span>}<Button disabled={busy} onClick={logout}>{busy?'正在退出…':'退出登录'}</Button></>}>
  <div className="stack extras">
   <div><h3>{session.ledgerName}</h3><p>{session.localContext==='acceptance'?'当前使用吉客云实单快照。核价、开票记录和收付款仅保存在这台电脑上，不回写原单。':session.localContext==='sample'?(session.localArchive==='private'?'模拟订单退出后清除，资料和版本保留在这台电脑。':'当前为临时模拟账套，退出后清除。'):session.localContext==='reports'?'仅读取本地报表文件，请核对文件日期。':session.localContext?'当前为本地服务，请核对数据来源。':'页面每分钟自动更新，编辑时暂停。外部平台按采集计划同步。'}{session.agent_feed&&'返点试算仅在本页保留，不入账。'}</p></div>
   {unifiedAdmin(session)&&<p>已开启统一管理员权限。销售岗位仍按本人授权范围访问，其他符合条件的内部员工及共享账号可管理业务和员工账号。</p>}
   {sharedAdmin(session)?<p>共享账号不能绑定个人飞书、订阅报表或接收私聊推送。请退出后用个人账号登录。飞书应用接入与检查需使用个人管理员账号。</p>:
     session.username.toLowerCase()==='preview'&&<p>共享账号无法绑定个人飞书。退出登录后可切换到个人账号。</p>}
   <div className="row settings-links">{hasModule(session,'assistant')&&<Button kind="link" onClick={()=>open('helper')}>业务助手</Button>}
    {session.role==='admin'&&<Button kind="link" onClick={()=>open('staff')}>员工账号</Button>}
    {hasModule(session,'feishu')&&<Button kind="link" onClick={()=>open('feishu')}>{sharedAdmin(session)?'个人飞书说明':'我的飞书'}</Button>}{hasModule(session,'assistant')&&<Button kind="link" onClick={()=>open('model')}>AI 设置</Button>}
    {session.role==='admin'&&<Button kind="link" onClick={()=>open('feishu-setup')}>{sharedAdmin(session)?'飞书应用接入 · 需个人管理员':'飞书应用接入与检查'}</Button>}
    {session.can_manage_contracts&&hasModule(session,'ads')&&<Button kind="link" onClick={()=>open('contracts')}>返点合同</Button>}
   </div>
   {session.role==='admin'&&session.localContext!=='acceptance'&&session.modules==null&&!loading&&!error&&data?.renewal_plan&&<SyncRenewal plan={data.renewal_plan}/>}
   {session.modules==null&&<div><h3>同步记录</h3>{loading?'正在读取…':error?<Button onClick={retry}>重试</Button>:data?.live_sources?.map((s,i)=><p className="feed-row" key={i}><b>{s.name||s.channel}</b><span>{s.state||(s.ok===false?'同步异常':'未报告')} · {s.as_of||s.attempted_at||'无同步时间'}
    {s.resume_at&&<small> · 续采进度 {s.resume_at}，上方时间为已发布窗口截止</small>}
    {s.hot_check&&<small> · 锁定量复核 {s.hot_check.attempted_at} · {s.hot_check.checked_barcodes}/{s.hot_check.total_barcodes} 个活跃条码 {s.hot_check.reason}</small>}
    {s.deadline&&<small className={s.deadline.state==='scheduled'?'':'feed-deadline'}>　{s.deadline.label}</small>}
    {s.channel==='supplier'&&s.as_of&&s.attempted_at&&<small> · 本轮尝试 {s.attempted_at}</small>}
    {s.channel==='supplier'&&pullPlanSummary(s.pull_plan)&&<small> · {pullPlanSummary(s.pull_plan).label}</small>}</span></p>)}</div>}
  </div>
 </Drawer>
}

function QuickLookup({day,go,last,adAccess,tradeAccess}){
 const [query,type]=useState(''),[date,change]=useState(day),[stock,toggle]=useState(!adAccess)
 const req=useRead(stock?'/api/trade/stock?include_jackyun=1':'')
 const result=useMemo(()=>stockView(req.data,query),[req.data,query])
 const items=useMemo(()=>result.partial?result.rows:stockSummary(result.rows).groups,[result])
 const accounts=useMemo(()=>accountsOn(date),[date,clients])
 const matches=accounts.filter(a=>query.trim()?[a.name,a.client.name,a.id].some(x=>x.toLowerCase().includes(query.toLowerCase().trim())):
     !last||a.client.id===last.client&&(!last.account||a.id===last.account))
 return <div className="stack live-helper">
   <div className="row">{adAccess&&<Button kind={stock?'plain':'primary'} onClick={()=>{type('');toggle(false)}}>账户消耗</Button>}
    {tradeAccess&&<Button kind={stock?'primary':'plain'} onClick={()=>{type('');toggle(true)}}>吉客云库存</Button>}</div>
   <input type="search" value={query} placeholder={stock?'条码、货号或商品名':'客户、账户或尾号'} onChange={e=>type(e.target.value)}/>
   {stock?<><p>{req.loading?'正在读取…':req.error||result.state!=='ready'?'库存暂不可用':(result.partial?'变动记录':'库存快照')+' · '+(req.data.jackyun.end||'时间未提供')+' · '+items.length+(result.partial?' 条明细':' 个规格')+(items.length>20?'，仅显示前 20 项':'')}</p>
    {!req.loading&&!req.error&&result.state==='ready'&&req.data?.jackyun&&
     <p role="status" className={req.data.jackyun.hot_check?.state==='complete'?'sub':'live-warn'}>{hotCheckText(req.data.jackyun)}</p>}
    <table><thead><tr><th>商品</th><th>仓库</th><th>{result.partial?'可用':'合计可用'}</th></tr></thead><tbody>
    {items.slice(0,20).map((r,i)=><tr key={i}><td>{stockName(r)||r.goodsNo} {stockSpec(r)}</td><td>{result.partial?r.warehouseName:r.rows.length===1?r.rows[0].warehouseName:r.warehouseCount+' 仓'}{r.issues?.length>0&&<div className="live-warn">分仓为负</div>}</td><td>{r.useQuantity??'—'} {stockUnit(r)}</td></tr>)}</tbody></table>
    <Button onClick={()=>go({page:'trade',view:'stock',q:query})}>{query.trim()?'查看匹配库存':'查看全部库存'}</Button></>:<>
    <DayPick day={date} setDay={change} label="助手查询日期"/>
    <p>{!query.trim()&&last?'当前客户'+(last.account?' · 尾号 '+last.account.slice(-4):'')+' · ':''}{matches.length} 户 · 按 {date} 的账户归属查询，缺报显示 —</p>
    <table><thead><tr><th>投放账户</th><th>尾号</th><th className="num">当日全域</th></tr></thead>
    <tbody>{matches.map(a=><tr key={a.id}><td><Button kind="link" onClick={()=>go(clientRoute(a.client,'daily',a.id),date)}>{a.name}</Button> · {a.client.name}</td><td>{a.id.slice(-4)}</td><td className="num">{money(a.cost)}</td></tr>)}</tbody></table>
   </>}
  </div>
}

const shortcuts={
 'invoice-names':{page:'names'},
 groups:{page:'trade',view:'groups'},orders:{page:'trade',view:'orders'},wms:{page:'trade',view:'wms'},
 alignment:{page:'trade',view:'alignment'},pricing:{page:'trade',view:'pricing'},performance:{page:'trade',view:'performance'},maintenance:{page:'trade',view:'maintenance'},
 stock:{page:'trade',view:'stock'},products:{page:'trade',view:'stock'},
 ads:{page:'ads',view:'accounts'},rebates:{page:'ads'},advances:{page:'finance',view:'funds'},
 finance:{page:'finance',view:'summary'},payables:{page:'finance',view:'pay'},
 deposits:{page:'finance',view:'funds'},settlements:{page:'finance',view:'receive'}
}
export function App({session,adsError}){
 const [compactRail,setCompactRail]=useState(()=>{
  try{return localStorage.getItem('hexu.nav.compact')==='1'}catch{return false}
 })
 function toggleRail(){
  setCompactRail(!compactRail)
  try{localStorage.setItem('hexu.nav.compact',compactRail?'0':'1')}catch{}
 }
 const acceptance=session.localContext==='acceptance'
 const suite=canVisit(session,{page:'suite'})
 const [panel,showPanel]=useState('')
 const modules=useLocalBook(suite?'modules':'')
 const hidden=modules.rows
 const [recent,setRecent]=useState([])
 async function saveModules(ids){
   if(modules.saving)return
   try{await modules.save(ids)}
   catch(error){toast(error.message||'设置保存失败，请刷新后重试。')}
 }
 // The local launcher's root redirects to the start page. Keep deep links on the app itself.
 const workspaceURL=r=>r.page==='suite'&&suite&&findFeature(r.view)?'/api/ui-preview/#local-'+findFeature(r.view).id:localReports(session)&&r.page==='ads'&&r.view==='brands'?'/api/ui-preview/#brand-spend':
   localMaterials(session)&&r.page==='ads'&&r.view==='materials'?'/api/ui-preview/#ad-materials':
   (acceptance?'/api/ui-preview':'')+pageURL(r)
 const adAccess=!!session.agent_feed
 const sales=!!session.desk_access?.includes('/api/sales-desk')
 const tradeAccess=hasModule(session,'trade'), assistant=hasModule(session,'assistant')||!!session.realAgent, feishu=hasModule(session,'feishu')
 const feishuLabel=sharedAdmin(session)?'飞书需个人账号':'飞书日报'
 const custom=session.modules!=null
 const canWechat=session.role!=='sales'&&['sample','reports'].includes(session.localContext)&&sales&&session.desk_writes?.includes('/api/sales-desk')
 function shortcutFor(hash){
  const key=hash.slice(1).split('?')[0]
  if(suite&&key.startsWith('local-')&&findFeature(key.slice(6)))return moduleRoute(key.slice(6))
  if(hash==='#invoice-pool'&&sales&&canUseFinance(session)&&!restrictedPreview(session))return {page:'desk',work:{name:'sales-desk',initial:'pool'}}
  if(['#collections','#unpaid','#receivables'].includes(hash))return {page:'desk',work:{name:'collection-desk',initial:hash==='#receivables'?'candidates':hash==='#unpaid'?'unpaid':undefined}}
  if(hash==='#ad-materials'&&localMaterials(session))return {page:'ads',view:'materials'}
  if(hash==='#brand-spend'&&localReports(session))return {page:'ads',view:'brands'}
  if(hash==='#stock-alerts')return stockAlerts
  if(hash==='#tax-export'&&session.desk_writes?.includes('/api/sales-desk')&&canUseFinance(session)&&!restrictedPreview(session))return {page:'desk',work:{name:'sales-desk',initial:'bulk'}}
  if(hash==='#wechat'&&canWechat)return {page:'desk',work:{name:'sales-desk',initial:'wechat'}}
  if(['center','connections'].includes(key))return {page:'settings'}
  const page=pageFromHash(hash)
  return page?{page}:Object.hasOwn(shortcuts,key)?shortcuts[key]:initial
 }
 const shortcut=shortcutFor(location.hash)
 const start=canVisit(session,shortcut)?shortcut:initial
 const initialAdDay=localMaterials(session)&&session.today?session.today:LAST_DAY
 const [scope,setScope]=useState({route:start,day:initialAdDay,range:null,last:null})
 const previousLatest=useRef(initialAdDay), pickedDay=useRef(false)
 // Follow new reports only in the default view. Keep historical selections and ranges intact.
 useLayoutEffect(()=>{
   const from=previousLatest.current, to=initialAdDay
   previousLatest.current=to
   if(!pickedDay.current&&to&&from!==to)setScope(old=>
    old.day===from&&!old.route.client&&!old.last&&!old.range?{...old,day:to}:old)
 },[initialAdDay])
 const [tradeDay,setTradeDay]=useState(session.today)
 const [adPriority,setAdPriority]=useState(true)
 const {route,day,range}=scope, page=route.page
 selectAdsDay(day)
 const selected=adTarget(route,scope.last)
 const customer=clients.find(c=>c.id===selected?.client)
 const last=customer&&(!selected.account||customer.accounts.some(a=>a.id===selected.account))?selected:null
 const scopeClient=last?customer.name:''
 const missing=selected&&!last
 const nearby=useMemo(()=>missing?nearestAssignment(day,selected.client,selected.account):null,
   [missing,day,selected?.client,selected?.account,clients])
 const canMap=canVisit(session,{page:'names'})
 const canArchive=localArchiveAvailable(session)&&canVisit(session,{page:'archive'})
 const mappingGuard=useRef(null),workspaceGuard=useRef(null)
 const mayLeave=()=>mappingGuard.current?.()!==false&&workspaceGuard.current?.()!==false
 const sampleInvoice={name:'sales-desk',initial:'aliases',order:{line_id:'JKY-'+'2'.repeat(64)}}
 function agentNavigate(r,d){
  if(!r||!canVisit(session,r)||r.page==='suite'&&(!suite||modules.loading||modules.error||hidden.includes(r.view))){
   toast('当前账号未开放该功能');return false
  }
  go(r,d)
  if(window.innerWidth<1200)setDock('min')
  return true
 }
 const [dock,setDock]=useState('closed')
 const canDock=assistant&&session.realAgent&&!session.ad_scoped
 const docked=canDock&&dock==='open'&&page!=='helper'
 function previewDesk(view,ids){
  if(!canDock||session.role!=='admin'||!canUseFinance(session)||restrictedPreview(session)||
     !session.desk_writes?.includes('/api/sales-desk')||(!['batch','bulk'].includes(view)&&!(view==='pool'&&session.localContext==='acceptance')))return
  const context={initial:view}
  if(view==='pool')context.stage='pending'
  if(ids){
   if(view!=='batch'||!Array.isArray(ids)||!ids.length||ids.length>50||!ids.every(id=>/^JKY-[a-f0-9]{64}$/.test(id)))return
   context.batchScope={recheck_ids:JSON.stringify(ids)}
  }
  openDesk('sales-desk',context)
  if(window.innerWidth<1200)setDock('min')
 }
 const [finder,setFinder]=useState('')
 const [directory,setDirectory]=useState(directoryDefault)
 const [rates,setRates]=useState({}),[message,say]=useState('')
 const timer=useRef()
 const desk=route.work
 const feature=isWorkspacePage(page)
 const [deskState,showDeskState]=useState(null)
 const setSection=React.useCallback(isCalibration=>showDeskState({desk,isCalibration}),[desk])
 const calibration=canMap&&(page==='names'||(page==='trade'&&['pricing','maintenance','alignment'].includes(route.view))||
   (desk?.name==='sales-desk'&&(deskState?.desk===desk?deskState.isCalibration:['price','incoming','aliases','batch','rules'].includes(desk.initial))))
 useEffect(()=>{
  showPanel('')
  if(page==='suite'&&findFeature(route.view))setRecent(prev=>[route.view,...prev.filter(id=>id!==route.view)].slice(0,4))
 },[route])
 const active=suite&&page==='suite'?(findFeature(route.view)?.section==='accounts'?'finance':findFeature(route.view)?.section):suite&&page==='trade'&&route.view==='wms'?'wms':calibration?'calibration':pageOwner(route)
 const closeFinder=()=>setFinder('')
 function open(name){
  if(name==='find'||name.startsWith('pick-'))return setFinder(name)
  go({page:name})
 }
 function openDesk(name,context={}){
  if(!session.desk_access?.includes('/api/'+name))return
  if(name==='sales-desk'&&context.initial==='names')return go({page:'names'})
  go({page:'desk',work:{...context,name}})
 }
 function back(){
  if(index.current)history.back()
  else go(initial)
 }
 function changeAssistantSection(tab){
  const target=['feishu','model'].includes(tab)?tab:'helper'
  if(target!==page)setScope(old=>({...old,route:{page:target}}))
 }
 function toast(msg){clearTimeout(timer.current);say(msg);timer.current=setTimeout(()=>say(''),2800)}
 function setDay(d){pickedDay.current=true;setScope(old=>nextScope(old,old.route,d))}
 function setRange(value){setScope(old=>({...old,range:value}))}
 function clearClient(){
  if(route.client)go({page:'ads'})
  setScope(old=>({...old,last:null,range:null}))
 }

 // Keep search text, identifiers and business dates out of persisted history.
 const entries=useRef(new Map()),index=useRef(0),counter=useRef(0)
 const memory=useRef({})
 function save(){
  const stack=entries.current
  stack.set(index.current,{scope,tradeDay,y:scrollY,memory:memory.current,position:window.navigation?.currentEntry?.index})
  // Older entries can still be opened through their route, without keeping
  // all search results in memory for an entire shift.
  while(stack.size>80)stack.delete(stack.keys().next().value)
 }
 useLayoutEffect(()=>{save();history.replaceState({compact:index.current},'',workspaceURL(route))},[scope,tradeDay])
 const restore=useEffectEvent(e=>{
  const destination=e.state?.compact
  if(destination===index.current)return
  if(!mayLeave()){
   // A jump from the history menu may span several entries. Entry IDs can
   // have gaps after a back + branch, so use actual positions when available.
   const delta=entries.current.get(index.current)?.position-window.navigation?.currentEntry?.index
   const ids=[...entries.current.keys()]
   history.go(delta||(entries.current.has(destination)?ids.indexOf(index.current)-ids.indexOf(destination):-1))
   return
  }
  closeFinder()
  const prev=entries.current.get(destination)
  if(prev){
   index.current=destination
   memory.current=prev.memory
   setScope(prev.scope)
   setTradeDay(prev.tradeDay)
   requestAnimationFrame(()=>window.scrollTo(0,prev.y))
   return
  }
  // A link opened in this tab already created a history entry.
  const target=shortcutFor(location.hash)
  if(target===stockAlerts&&tradeAccess){
   setThreshold(defaultThreshold)
   stock.retry()
  }
  go(canVisit(session,target)?target:initial,undefined,true)
 })
 useEffect(()=>{
  history.scrollRestoration='manual'
  function keys(e){if((e.metaKey||e.ctrlKey)&&e.key.toLowerCase()==='k'&&!document.querySelector('dialog[open]')){e.preventDefault();setFinder('find')}}
  window.addEventListener('keydown',keys)
  const unsubscribe=onWorkspaceHistory(e=>restore(e))
  return ()=>{window.removeEventListener('keydown',keys);unsubscribe();clearTimeout(timer.current)}
 },[])
 function go(r,d,replace=false){
  if(!canVisit(session,r))return
  if(r.desk){
   const {desk,...context}=r
   return openDesk(desk,desk==='ad-monitor'?{account:last?.account||'',client:scopeClient||'',through:day,...context}:context)
  }
  if(r.pick)return open('pick-'+r.pick)
  if(!replace&&!r.lineId&&r.page!=='auto-review'&&r.page===page&&(page==='names'||(feature&&!desk&&page!=='products'))){closeFinder();return}
  if(!replace&&!mayLeave())return
  if(r.page==='ads'&&!r.client&&page!=='ads')setDirectory(directoryDefault)
  if(d)pickedDay.current=true
  // Only carry the user's order filters across the two work areas. Never put them in the URL.
  const related=t=>t.page==='names'||t.page==='trade'&&['orders','alignment','pricing','maintenance'].includes(t.view)
  if(related(route)&&related(r)&&!('q' in r)&&!('clientFilter' in r)){
   r={...r,q:memory.current.q??route.q??'',clientFilter:memory.current.client??route.clientFilter??''}
  }
  const next=nextScope(scope,r,d)
  if(page==='structure'&&r.page==='finance'){next.last=null;next.range=null}
  closeFinder();save()
  for(const id of entries.current.keys())if(id>index.current)entries.current.delete(id)
  index.current=++counter.current
  memory.current=page==='exceptions'&&r.page==='structure'?{mapTab:'data'}:{}
  if(!replace)history.pushState({compact:index.current},'',workspaceURL(r))
  setScope(next);window.scrollTo(0,0)
 }
 useLayoutEffect(()=>{if(route.restore)window.scrollTo(0,route.restore)},[route])
 function primary(r){
  if(r.page==='ads'&&page==='ads')setDirectory(directoryDefault)
  if(r.page==='trade'&&sales&&canVisit(session,shortcuts.orders))return go(shortcuts.orders)
  go(r)
 }
 // Share one in-memory read between the dashboard and its inventory drill-down.
 // Leaving both screens releases the snapshot. No business data is persisted.
 const localHome=(acceptance||session.full_suite)&&session.role==='admin'&&!custom&&canMap&&session.desk_access?.includes('/api/collection-desk')
 const needsStock=tradeAccess&&((!localHome&&page==='home'&&adAccess&&!custom)||(page==='trade'&&route.view==='stock')||finder==='find')
 const stock=useRead(needsStock?'/api/trade/stock?include_jackyun=1':'',{auto:true,paused:!!finder})
 const base=session.stockThreshold
 const defaultThreshold=Number.isInteger(base)&&base>=0&&base<=999999999?base:10
 const [threshold,setFilter]=useState(()=>stockFilter(session,shortcut===stockAlerts,defaultThreshold))
 function setThreshold(value){
  setFilter(value)
  try{
   if(value===defaultThreshold)sessionStorage.removeItem(thresholdKey)
   else if(session.preferenceScope)sessionStorage.setItem(thresholdKey,JSON.stringify({scope:session.preferenceScope,base:defaultThreshold,value}))
  }catch{/* The filter still works in memory. */}
 }
 // Watch an explicit refresh across navigation so the dashboard cannot keep the old result.
 const refreshJob=useStockRefresh(!acceptance&&session.can_refresh_stock&&page==='trade'&&route.view==='stock',stock.retry)
 const inventory={...stock,threshold,setThreshold,defaultThreshold,job:refreshJob}
 const balances=useHomeBalances(session,page==='home')
 const props={route,go,day,setDay,tradeDay,setTradeDay,toast,last,scopeClient,clearClient,session,inventory,openDesk}
 const scopeWarning=missing&&<section className="stack" aria-label="客户范围待选择">
   <div className="page-heading"><h1>{page==='finance'?'财务':'客户与广告'}</h1><DayPick day={day} setDay={setDay} label="核对截止日"/></div>
   <div className="panel stack scope-warning">
    <strong>{nearby?.name||customer?.name||'已选客户'}{selected.account&&' · 账户尾号 '+selected.account.slice(-4)}</strong>
    <p role="status">{day} 没有该客户或账户的归属记录。请重新选择日期或客户，当前不会自动查询全部客户。</p>
    <div className="row">
     {nearby&&<Button kind="primary" onClick={()=>setDay(nearby.day)}>查看 {nearby.day}</Button>}
     {customer&&<Button onClick={()=>go(clientRoute(customer))}>查看该客户当天全部账户</Button>}
     <Button onClick={()=>open('pick-daily')}>更换客户</Button>
     <Button kind="link" onClick={clearClient}>{page==='finance'?'查看全部获准客户':'返回客户清单'}</Button>
    </div>
   </div>
 </section>
 const business={...props,modulesPanel:suite?showPanel:null,day:tradeDay,setDay:setTradeDay}
 const salesOnly=!tradeAccess&&canVisit(session,shortcuts.orders)
 const collection=custom&&!hasModule(session,'finance')&&session.desk_access?.includes('/api/collection-desk')
 const current=salesOnly&&page==='trade'&&route.view==='performance'?'performance':calibration?'calibration':collection&&desk?.name==='collection-desk'?'collection':
   salesOnly&&((page==='trade'&&['orders','performance'].includes(route.view))||desk?.name==='sales-desk')?'orders':active==='wms'?'trade':active
 const entry=(id,label,Icon,click)=>({id,label,Icon,click})
 const menu=nav.filter(([page])=>canVisit(session,{page})).map(([id,label,Icon])=>entry(id,label,Icon,()=>primary({page:id})))
 const follow=canVisit(session,{page:'sales_follow'})
 const customerPages=[['my_clients','客户档案',IconUsers],['my_quotes','销售报价单',IconFileInvoice],['repurchase','复购提醒',IconBell]]
 for(const [id,label,Icon] of customerPages)if(canVisit(session,{page:id}))menu.push(entry(id,label,Icon,()=>go({page:id})))
 if(follow)menu.push(entry('sales_follow','客户跟进',IconCalendarEvent,()=>go({page:'sales_follow'})))
 if(salesOnly)menu.push(entry('orders','销售单',IconFileInvoice,()=>go(shortcuts.orders)))
 if(salesOnly&&canVisit(session,shortcuts.performance))menu.push(entry('performance','我的业绩',IconReceipt,()=>go(shortcuts.performance)))
 if(session.role==='sales'&&canVisit(session,{page:'my_products'}))menu.push(entry('my_products','产品管理',IconPackages,()=>go({page:'my_products'})))
 if(canVisit(session,{page:'auto-review'}))menu.push(entry('auto-review',session.role==='sales'?'我的异常':'自动校对',IconClipboardList,()=>go({page:'auto-review'})))
 if(canVisit(session,{page:'exceptions'}))menu.push(entry('exceptions','异常工作台',IconClipboardList,()=>go({page:'exceptions'})))
 if(canVisit(session,{page:'distribution'}))menu.push(entry('distribution','分销客户关系',IconUsers,()=>go({page:'distribution'})))
 if(canVisit(session,{page:'crosscheck'}))menu.push(entry('crosscheck','订单校对',IconClipboardList,()=>go({page:'crosscheck'})))
 if(collection)menu.push(entry('collection','应收池',IconReceipt,()=>openDesk('collection-desk')))
 if(suite){
  menu.push(entry('operations','销售与运营',IconClipboardList,()=>showPanel('operations')),
    entry('analytics','统计',IconChartBar,()=>showPanel('analytics')))
 }
 if(canMap)menu.push(entry('calibration','校准维护',IconAdjustmentsHorizontal,()=>go(shortcuts.pricing)))
 if(canArchive)menu.push(entry('archive','资料空间',IconFolder,()=>go({page:'archive'})))
 if(feishu)menu.push(entry('feishu',feishuLabel,IconBell,()=>open('feishu')))
 if(session.role==='admin')menu.push(entry('staff','账号管理',IconUsers,()=>open('staff')))
 if(canVisit(session,{page:'structure'}))menu.push(entry('structure','系统结构',IconLayoutGrid,()=>go({page:'structure'})))
 const helper=entry('helper','业务助手',IconSparkles,()=>open('helper'))
 if(assistant&&canDock)menu.push(helper)
 const more=entry('more','更多功能',IconLayoutGrid,()=>setFinder('tools'))
 const desktop=[...railItems(menu,current,session.role,5),more]
 const mobile=[...railItems(menu,current,session.role,4),more]
 function navButton(item,phone=false){
  const {id,label,Icon,click}=item,on=id===current
  return <button key={id} type="button" data-more={id==='more'||undefined} title={label} aria-label={label}
    aria-current={on?'page':undefined} className={'rail-btn'+(on?' on':'')} onClick={click}>
    <Icon size={19}/><span>{phone?mobileLabel(item):label}</span></button>
 }
 const rightPage=feature&&<WorkspaceContext.Provider key={index.current} value={{back,guard:workspaceGuard,setSection}}>
   <ArchiveContext.Provider value={canArchive?initial=>go({page:'archive',initial}):null}>
   <React.Suspense fallback={<p role="status">正在打开页面…</p>}>
    {page==='distribution'&&canVisit(session,{page})&&<DistributionPage initialShop={route.initialShop} {...{session,go,back}}/>}
    {page==='auto-review'&&canVisit(session,{page})&&<AutoReview {...{go,back}} memory={memory.current} initialFilter={route.filter} initialReason={route.reason} initialQuery={route.q} initialExact={route.exact}/>}
    {page==='exceptions'&&canVisit(session,{page})&&<Exceptions {...{go,back}} memory={memory.current}/>}
    {page==='structure'&&canVisit(session,{page})&&<SystemStructure {...{session,go,back,hidden,modules}} memory={memory.current} manage={()=>showPanel('all')}/>}
    {customerPages.some(([id])=>id===page)&&canVisit(session,{page})&&<SalesClients {...{page,session,go,back,openDesk}} initial={route.clientId} productId={route.productId} memory={memory.current}/>}
    {page==='sales_follow'&&follow&&<SalesFollow {...{session,go,openDesk,back,canArchive}} memory={memory.current}/>}
    {['my_products','crosscheck'].includes(page)&&<SalesCatalog key={JSON.stringify([page,route.lineId,route.q])} initialLine={route.lineId||''} initialQuery={route.q||''} {...{page,session,openDesk,back,go,canArchive}}/>}
    {page==='archive'&&canArchive&&<LocalArchive initial={route.initial} back={back} guard={workspaceGuard} generateEnabled={session.role==='admin'&&session.localContext==='acceptance'}/>}
    {page==='desk'&&<DeskHost {...{desk,session,openDesk,day,adPriority,setAdPriority}} close={back}/>}
    {page==='products'&&<ProductLibrary session={session} initial={route.q||''} close={back}/>}
    {page==='contracts'&&<ContractPanel close={back}/>}
    {page==='staff'&&<StaffAdmin session={session} close={back} onHandoff={name=>openDesk('collection-desk',{initialBill:'负责人='+name})}/>}
    {(page==='settings'||page==='feishu-setup')&&<Preferences shortcut={page==='feishu-setup'} close={back} {...{session,open}}/>}
    {['helper','feishu','model'].includes(page)&&
     <EmployeeAssistant reportTime={route.reportTime} navigate={agentNavigate} initial={page} onSection={changeAssistantSection} close={back} {...{day,session,last}}>
       {(tradeAccess||adAccess)&&<QuickLookup {...{day,go,last,adAccess,tradeAccess}}/>}
     </EmployeeAssistant>}
   </React.Suspense>
   </ArchiveContext.Provider>
  </WorkspaceContext.Provider>
 return <GridScope.Provider value={acceptance?session.username+'.'+session.role:''}>
  <a href="#erp-main" className="erp-skip" onClick={e=>{
   const main=document.getElementById('erp-main')
   if(!main)return
   e.preventDefault()
   main.focus({preventScroll:true})
   window.scrollTo({top:0,behavior:'instant'})
  }}>跳到主要内容</a>
  <aside id="erp-rail" data-compact={compactRail} className={suite?"rail hx-local":"rail"} aria-label="主导航">
   <button aria-label="禾序 ERP 工作台" className="brand-ux" onClick={()=>go(initial)}><Mark/><strong>禾序</strong><small>ERP</small></button>
   <div className="rail-group">{desktop.map(item=>navButton(item))}</div>
   <div className="rail-bottom">
    {assistant&&!canDock&&navButton(helper)}
    {navButton(entry('settings','设置',IconSettings,()=>open('settings')))}
    <div className="rail-user"><span className="avatar">{session.username[0]}</span><span>{session.username}<small>{job(session)}</small></span></div>
   </div>
  </aside>
  <div className="frame erp-frame" data-docked={docked}>
   <header className="bar">
    <button className="hx-collapse" aria-controls="erp-rail" aria-expanded={!compactRail} title={compactRail?'展开导航':'收起导航'} aria-label={compactRail?'展开导航':'收起导航'} onClick={toggleRail}>
     {compactRail?<IconLayoutSidebarLeftExpand size={19}/>:<IconLayoutSidebarLeftCollapse size={19}/>}
    </button>
    <button className="mobile-menu" aria-label="返回工作台" onClick={()=>go(initial)}><Mark/><strong>禾序</strong></button>
    <button className="finder" aria-label="全局搜索" aria-keyshortcuts="Meta+k Control+k" onClick={()=>open('find')}><IconSearch size={17}/><span>{custom?'搜索已授权功能':adAccess?'搜索功能、客户、账户或订单':session.desk_access?.includes('/api/sales-desk')?'搜索订单、商品或功能':'搜索商品或功能'}</span><kbd>{/Mac|iPhone|iPad/.test(globalThis.navigator?.platform)?'⌘':'Ctrl'} K</kbd></button>
    {last&&!route.client&&!feature&&<div className="scope-chip">
     <button aria-label="返回当前客户" onClick={()=>go(last)}>上次所选 · {scopeClient} · {last.account?last.account.slice(-4):'全部账户'}</button>
     <button aria-label="清除当前客户" onClick={clearClient}>×</button>
    </div>}
    <div className="bar-tools">
     {canUseFinance(session)&&!restrictedPreview(session)&&hasModule(session,'sales')&&session.desk_writes?.includes('/api/sales-desk')&&
      <FinanceInbox key={session.username} openDesk={openDesk}/>}
     {canDock&&page!=='helper'&&<button className="hx-side-toggle" aria-label="AI 侧栏" aria-expanded={docked} onClick={()=>setDock(docked?'min':'open')}><IconSparkles size={17}/><span>AI 助手</span></button>}<button className="mode-info" onClick={()=>open('settings')}><IconDeviceDesktop size={15}/>{session.ledgerName}{acceptance?<span className="wide"> · 仅保存到本机</span>:!custom&&<span className="wide"> · 同步记录</span>}</button>
    {assistant&&!canDock&&<button className="only-mobile icon-btn" aria-label="业务助手" onClick={()=>open('helper')}><IconSparkles size={19}/></button>}
    <button className="only-mobile icon-btn" aria-label="设置" onClick={()=>open('settings')}><IconSettings size={19}/></button></div>
   </header>
   <main id="erp-main" tabIndex={-1}>
    <UpdateStatus/>
    <div id="assistant-board" />
    {(acceptance||session.reportAutomation)&&canDock&&['admin','sales'].includes(session.role)&&<React.Suspense fallback={null}><Focus key={session.username} session={session} home={page==='home'} go={go} openDesk={openDesk}/></React.Suspense>}
    {desk?.name!=='collection-desk'&&<CollectionReminder session={session} openDesk={openDesk}/>}
    {session.financeRehearsal&&<aside role="status" className="live-warn"><b>财务演练 · 隔离副本</b>　真实订单按采集时点回放，核价和票据凭证为模拟资料。操作仅留在副本，勿用于实际开票。</aside>}
    {feature?<>{session.localContext==='sample'&&(page!=='archive'||session.localArchive==='trial')&&<aside className="live-warn demo-notice" role="status">{session.localArchive==='trial'?'仅供测试 · 请用模拟文件，演练结束后清除。':'本机演练 · 使用模拟数据，操作不影响正式账套。'}</aside>}{rightPage}</>:<>
    {session.localContext==='sample' ?
     page==='names'?<aside className="live-warn" role="status">本机演练 · 商品与发票均为模拟资料，关闭本地服务后清除。</aside>:<aside className="live-warn" role="status"><b>演练账套</b>　订单、客户和消耗均为模拟数据，不能用于对账。{sales&&canUseFinance(session)&&<Button kind="link" onClick={()=>openDesk('sales-desk',sampleInvoice)}>体验四方品名映射</Button>}　{canArchive&&session.localArchive==='private'?'业务演练记录退出后清除，资料空间单独保存在本机。':'结束本机服务后记录会清除，请先导出要保留的结果。'}</aside> :
     session.localContext==='reports' ?
     <aside className="live-warn" role="status"><b>本地报表</b>　按导入文件统计，未实时连接平台。请核对报表日期和账户范围。</aside> :
     session.localContext==='local' ?
     <aside className="live-warn" role="status"><b>本地临时账套</b>　尚未确认数据来源，请勿用于对账。</aside> : null}
    {page==='home'&&!localHome&&<DailyChecks {...{balances,session,open,openDesk,go,feishu}} full={adAccess&&!custom}/>}
    <React.Suspense fallback={<p role="status">正在打开工作区…</p>}>{!acceptance&&page==='home'&&session.role==='admin'&&session.syncNotices?.length>0&&
    <aside className="live-warn" role="status">
     <b>吉客云采集计划需核对</b>　{session.syncNotices.map(n=>n.name).join('、')}
     <Button kind="link" onClick={()=>open('settings')}>查看截止时间</Button>
    </aside>}
   {missing&&page!=='names'&&page!=='ads'&&page!=='finance'&&<aside className="live-warn" role="status">
    {nearby?.name||'已选客户'}在 {day} 无对应归属。<Button kind="link" onClick={()=>go(selected)}>重新选择日期或客户</Button>
   </aside>}{page!=='names'&&adsError&&<div className="panel live-warn" role="alert">{adsError} 稍后会自动重试。</div>}{page==='names'&&canMap?
    <Names go={go} sample={session.localContext==='sample'&&session.trialSheets?.mapping} guard={mappingGuard} back={back} goOrders={()=>go(shortcuts.orders)}/>:
    page==='suite'&&suite?modules.loading?<p role="status">正在读取模块设置…</p>:modules.error?<p role="alert">无法读取启用状态，请刷新后重试。</p>:<LocalSuite {...{route,go,session,hidden,back}} show={showPanel} save={saveModules}/>:
    page==='home'?(follow?<SalesFollow home key={index.current} {...{session,go,openDesk,back,canArchive}} memory={memory.current}/>:localHome?<SalesWorkbench {...business} memory={memory.current} adsDay={day} balances={balances}/>:adAccess&&!custom?<Overview balances={balances} {...props} range={range}/>:<div className="stack">
    <h1>{session.role==='sales'?'我的销售工作台':'经营工作台'}</h1><section className="panel stack"><h2>{session.role==='sales'?'订单与客户跟进':'常用业务'}</h2>
    {custom&&<p className="sub">{session.username} · {job(session)} · {session.role==='sales'?'仅授权范围内的订单及应收，可查审核状态和提交开票需求':'仅显示已授权的功能'}</p>}
    <div className="row">{adAccess&&<Button kind="primary" onClick={()=>go(shortcuts.ads)}>客户与广告</Button>}
    {tradeAccess&&<Button kind="primary" onClick={()=>go(shortcuts.groups)}>查看开团排期</Button>}
    {feishu&&<Button onClick={()=>open('feishu')}>{feishuLabel}</Button>}
    {custom&&assistant&&<Button onClick={()=>open('helper')}>业务助手</Button>}
    {tradeAccess&&<Button onClick={()=>go(shortcuts.stock)}>查看库存</Button>}
    {hasModule(session,'finance')&&<Button onClick={()=>go(shortcuts.settlements)}>核对应收应付</Button>}</div>
    <div className="row">{sales&&<><Button onClick={()=>go({page:'trade',view:'orders'})}>搜索销售单</Button>
      {canUseFinance(session)&&!restrictedPreview(session)&&<Button kind="primary" onClick={()=>openDesk('sales-desk',{initial:'pool'})}>开票池</Button>}
      {canVisit(session,shortcuts.performance)&&<Button onClick={()=>go(shortcuts.performance)}>销售业绩</Button>}
      {session.role!=='sales'&&<Button onClick={()=>openDesk('sales-desk')}>{deskLabels(session).sales}</Button>}
      </>}{session.desk_access?.includes('/api/collection-desk')&&<Button onClick={()=>openDesk('collection-desk')}>{deskLabels(session).collection}</Button>}</div>
      {!custom&&!sales&&
      <p className="sub">当前岗位未授权查看千川日报和吉客云销售明细。</p>}</section>
   </div>):scopeWarning&&(page==='ads'||page==='finance')?scopeWarning:page==='ads'?<AdReports {...props} localReport={localReports(session)} localMaterials={localMaterials(session)} {...{adPriority,setAdPriority}} directory={directory} update={vals=>setDirectory(old=>({...old,...vals}))} rates={rates} setRates={setRates} range={range} setRange={setRange}/>:page==='trade'?<Trade key={index.current} {...business} memory={memory.current}/>:<Finance {...business} openSettings={()=>open('settings')}/>}</React.Suspense></>}</main>
  </div>
  {canDock&&dock!=='closed'&&<aside className="hx-side" hidden={!docked} aria-label="AI 业务助手">
   <header><IconSparkles size={19}/><strong>业务助手</strong>
    <button onClick={()=>setDock('min')}>收起</button>
    <button aria-label="结束对话" title="结束对话并关闭" onClick={()=>{if(window.confirm('关闭将清除侧栏对话和草稿。要继续吗？'))setDock('closed')}}>×</button></header>
   <React.Suspense fallback={<p>正在打开助手…</p>}><SideAgent docked dockVisible={docked} activeRoute={route} navigate={agentNavigate} previewDesk={previewDesk} session={session} real live role={session.role}/></React.Suspense>
  </aside>}
  <nav className="nav-mobile" style={{gridTemplateColumns:'repeat('+mobile.length+', minmax(0,1fr))'}} aria-label="主导航">{mobile.map(item=>navButton(item,true))}</nav>
  {suite&&panel&&<SuitePicker structure={canVisit(session,{page:'structure'})&&page!=='structure'} modules={modules} initial={panel} close={()=>showPanel('')} {...{go,hidden,recent}} save={saveModules}/>}
  {finder&&<Finder tools={finder==='tools'} showPanel={showPanel} hidden={hidden} key={finder} pick={finder.startsWith('pick-')?finder.slice(5):''} close={closeFinder} {...{go,last,day,adAccess,stock,session}}/>}
  {message&&<div className="toast" role="status">{message}</div>}
 </GridScope.Provider>
}
