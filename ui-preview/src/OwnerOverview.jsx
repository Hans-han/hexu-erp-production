import React from 'react'
import {IconArrowUpRight,IconChartBar,IconWallet,IconChartLine,IconAlertTriangle,IconPackages,IconCircleFilled} from '@tabler/icons-react'
import {Button,money,number} from './ui.jsx'
import {orderStatus} from './OrderSource.jsx'
import {coverage,overviewCost,adCapture} from './liveModel.js'
import {dates} from './liveReporting.js'
import {useRead} from './liveApi.js'
import {adsEvidence,financeEvidence,financeRowCoverage,safeAmount,grossProfitEvidence,sumVerified} from './ownerBoardData.js'
import './ownerOverview.css'
const OwnerCockpit=React.lazy(()=>import('./OwnerCockpit.jsx'))

const display=v=>safeAmount(v)===null?'待核实':money(v)
const stamp=(value)=>value?.slice(0,10)
const adsDayName=day=>day.slice(5).replace('-','/')
const coverageLabel=(n,t)=>t?n+' / '+t+' 个来源有金额':'未见可核金额'
const billLabel=g=>[Number.isSafeInteger(g.known)&&Number.isSafeInteger(g.count)?'已确认本金 '+number(g.known)+' / '+number(g.count)+' 笔':'',Number.isSafeInteger(g.pending)?'待确认／复核 '+number(g.pending)+' 笔':''].filter(Boolean).join(' · ')
const salesStatus=(p)=>p.loading?'读取中':p.error?'读取失败':p.data?.state==='stale'?'历史快照':p.data?.state==='ready'?'已核快照':'无有效快照'
const financeStatus=s=>({ready:'吉客云财务快照已接入',stale:'吉客云财务快照过期',error:'吉客云财务读取失败',restricted:'仅内部应收来源',unconfigured:'未接入吉客云财务快照'})[s]||'吉客云财务来源未确认'

function KPI({id,label,value,detail,icon:Icon,tint,action,click,fallback='待核实'}) {
 return <button type="button" className={'ob-kpi ob-'+tint} onClick={click}
   aria-labelledby={id+'-label'} aria-describedby={id+'-value '+id+'-detail '+id+'-action'}>
  <span className="ob-kpi-label" id={id+'-label'}><span className="ob-icon"><Icon size={18} aria-hidden="true"/></span>{label}</span>
  <strong id={id+'-value'} className={safeAmount(value)===null?'ob-wait':undefined}>{safeAmount(value)===null?fallback:money(value)}</strong>
  <small id={id+'-detail'}>{detail}</small>
  <span className="ob-kpi-action" id={id+'-action'}>{action}<IconArrowUpRight size={14} aria-hidden="true"/></span>
 </button>
}

function BarChart({rows,day,enabled,go}) {
 const [details,setDetails]=React.useState(false)
 const max=Math.max(...rows.map(r=>r.amount??0),1)
 const used=rows.filter(r=>r.amount!==null).length
 const openDay=d=>go({page:'ads',view:'accounts'},d)
 const caption=r=>r.amount===null?'未取得日报':display(r.amount)+(r.full?'':' · 部分已报')
 return <section className="ob-chart panel" aria-labelledby="ob-trend">
  <header><div><h3 id="ob-trend">千川消耗 · 近 7 天</h3><p>有金额 {used} / {rows.length} 天；点击日期核对账户日报，未上报不算零。</p></div></header>
  <div className="ob-bars" role="group" aria-label={'截至 '+day+' 的千川日报，按日查看投放明细'}>
   {rows.map(r=>{
    const Tag=enabled?'button':'div'
    return <Tag key={r.day} className={'ob-bar'+(r.full?'':' ob-partial')}
      {...(enabled?{type:'button','aria-label':r.day+' 投放明细，'+caption(r),onClick:()=>openDay(r.day)}:{})}
      title={r.day+' · '+caption(r)}>
     <span className="ob-stick-space" aria-hidden="true">{r.amount===null?<span className="ob-no-bar">—</span>:
       r.amount===0?<span className="ob-zero-bar">0</span>:<i style={{height:Math.max(2,Math.round(r.amount/max*100))+'%'}}/>}</span>
     <span>{adsDayName(r.day)}</span>
    </Tag>
   })}
  </div>
  <div className="ob-legend"><span><IconCircleFilled size={8}/>本日可见账户已报</span><span><i/>部分已报</span><span>— 无可核金额</span>
   <Button kind="link" aria-expanded={details} onClick={()=>setDetails(!details)}>{details?'收起逐日金额':'看逐日金额'}</Button>
  </div>
  {details&&<dl className="ob-ad-days">{rows.map(r=><div key={r.day}><dt>{enabled?<Button kind="link" onClick={()=>openDay(r.day)} aria-label={r.day+' 账户日报'}>{r.day}</Button>:r.day}</dt><dd>{caption(r)}</dd></div>)}</dl>}
 </section>
}

function StatusChart({evidence}) {
 const rows=Array.isArray(evidence.data?.rows)?evidence.data.rows.filter(r=>Number.isSafeInteger(r.orders)&&r.orders>0).sort((a,b)=>b.orders-a.orders).slice(0,5):[]
 const max=rows[0]?.orders||1
 return <section className="ob-chart panel" aria-labelledby="ob-dist">
  <header><div><h3 id="ob-dist">订单状态分布</h3><p>按原单状态列出订单量前五，不代表回款。</p></div></header>
  {rows.length?<div className="ob-status">
   {rows.map(r=><div key={r.status}><span>{orderStatus(r)}</span><i><em style={{width:r.orders/max*100+'%'}}/></i><b>{number(r.orders)} 单</b></div>)}
  </div>:<p className="ob-empty" role="status">{evidence.data?.state==='ready'&&evidence.data?.summary?.orders===0?'该区间无订单。':'未取得订单状态分布。'}</p>}
 </section>
}

export default function OwnerOverview({memory,session,day,adsDay=day,evidence,pool,invoices,go,openDesk}) {
 const allowed=session.role==='admin'&&!session.ad_scoped
 const adsAllowed=session.agent_feed===true
 const datesShown=dates(adsDay,7)
 const ad=datesShown.map(d=>({day:d,...(adsAllowed?adsEvidence(overviewCost(d),coverage(d)):adsEvidence(null,null))}))
 const selectedAd=ad.at(-1)
 const orders=evidence.data?.summary
 const complete=evidence.data?.completed
 const start=stamp(evidence.data?.start), end=stamp(evidence.data?.end), captured=stamp(evidence.data?.observed_at)
 const through=start&&end&&day?[day,end].sort()[0]:''
 const window=through&&through>=start?start+' 至 '+through:'未取得快照区间'
 const profitPath=allowed&&session.localContext==='acceptance'&&through&&through>=start
    ?'/api/local-stats?'+new URLSearchParams({view:'attribution',summary:'profit',from:start,to:through}):''
 const profitRead=useRead(profitPath)
 const profit=grossProfitEvidence(profitRead.data)
 const profitDetail=profitRead.loading?'正在核对订单成本':profitRead.error?'成本凭证未能读取':
   profit.amount===null?(profit.lines?'缺可比出库成本 · '+number(profit.lines)+' 行待核':'暂无可核成本明细'):
   number(profit.known)+' / '+number(profit.lines)+' 行成本可核'+(profit.partial?' · 仅小计':'')
 const completedValue=complete?.unknown_sales>0?null:complete?.sale_cents
 const completedDetail=evidence.loading?'正在读取吉客云订单':evidence.error?'吉客云订单暂未读取':
   complete?.unknown_sales>0?'已有完单但 '+number(complete.unknown_sales)+' 行缺金额':
   complete?number(complete.orders)+' 单 · '+window:'未取得完单快照'
 if(!allowed)return null
 const groups=Array.isArray(pool.data?.groups)?pool.data.groups:[]
 const rec=financeEvidence(groups,'received'), late=financeEvidence(groups,'late_amount')
 const lateCount=sumVerified(groups.map(g=>g.late_count))
 const arCoverage=financeRowCoverage(groups)
 const asof=stamp(pool.data?.today)
 const financeNote=financeStatus(pool.data?.source?.state)
 const financeWhen=asof?'截至 '+asof:'时点待核'
 const goOrder=()=>go({page:'trade',view:'orders'}), goCost=()=>go({page:'trade',view:'pricing'}),
   goCash=()=>go({page:'suite',view:'ledger'}),goDue=()=>openDesk('collection-desk',{initial:'late'}),
   goAds=()=>go({page:'ads',view:'accounts'},adsDay)
 const financeMissing=pool.loading?'正在核对应收池':pool.error?'应收池暂未读取':arCoverage.pending>0
   ?number(arCoverage.pending)+' 笔待确认或复核':'暂无已核凭证'

 const adState=selectedAd.amount===null?'无可核金额':selectedAd.full?'本日可见账户均已报':'部分已报，非全盘'
 const adFoot=adsAllowed&&selectedAd.accounts?number(selectedAd.received)+' / '+number(selectedAd.accounts)+' 户已报':'尚无账户日报'
 const controlRows=[
  {name:'商品销售金额',metric:orders?.sale_cents,when:window,source:'吉客云销售原单',state:salesStatus(evidence),note:'含未完成订单，不等于回款'},
  {name:'已完成销售金额',metric:completedValue,when:window,source:'吉客云完成状态',state:salesStatus(evidence),note:'仅状态为已完成的订单行，不等于回款'},
  {name:'可计算毛利',metric:profit.amount,when:window,source:'已完成原单、可比出库成本',state:profitDetail,note:'同一税务口径下销售额减出库成本，未扣其他费用；不代表完整利润'},
  ...groups.flatMap(g=>[
   {name:'已登记净回款',metric:g.received,when:financeWhen,source:g.origin,state:billLabel(g)||coverageLabel(safeAmount(g.received)===null?0:1,1),note:'已登记收款减已登记退款；非银行总入账'},
   {name:'可催未收',metric:g.balance,when:financeWhen,source:g.origin,state:billLabel(g)||coverageLabel(safeAmount(g.balance)===null?0:1,1),note:safeAmount(g.late_amount)!==null?'其中逾期 '+money(g.late_amount):'逾期金额待核'},
   {name:'已确认逾期应收',metric:g.late_amount,when:financeWhen,source:g.origin,state:billLabel(g)||financeMissing,note:'仅统计可核已逾期应收，待复核单不计入'},
  ]),
  ...(!groups.length?[{name:'应收与回款',metric:null,when:financeWhen,source:'应收池',state:pool.loading?'读取中':pool.error?'读取失败':'没有已登记金额',note:financeNote}]:[]),
  {name:'千川已报消耗',metric:selectedAd.amount,when:adsDay,source:'千川账户日报',state:adState,note:adFoot},
 ]
 return <section className="ob-main" aria-label="经营总盘">
  <div className="ob-hero"><div>
   
   <h1>经营总盘</h1>
   <p>{captured?'订单快照 · '+captured:'订单快照待核'}　各项按来源日期统计</p>
  </div><div className="ob-hero-links">
   <Button kind="link" onClick={()=>document.getElementById('ob-sheet')?.focus()}>核对来源</Button>
   <Button kind="soft" onClick={()=>go({page:'finance'})}>财务总览</Button>
   <Button kind="primary" onClick={goOrder}>查看销售单 <IconArrowUpRight size={15}/></Button>
  </div></div>
  {profitPath&&<React.Suspense fallback={<small>正在加载经营驾驶舱…</small>}>
    <OwnerCockpit {...{memory,through,invoices,go,openDesk,lateCount,adsAllowed}}/>
    <h2 className="oc-archive">累计与时点 · 各来源独立统计</h2>
  </React.Suspense>}
  <div className="ob-kpis">
   <KPI id="ob-sales" label="已完成销售" value={completedValue} detail={completedDetail} icon={IconPackages} tint="sale" action="核对销售单" click={goOrder}/>
   <KPI id="ob-profit" label="可计算毛利" value={profit.amount} detail={profitDetail} icon={IconChartLine} tint="profit" action="核对成本" click={goCost} fallback="暂不可算"/>
   <KPI id="ob-cash" label="已登记净回款" value={rec.amount} detail={rec.amount==null?financeMissing:'已登收款减退款 · '+(arCoverage.pending>0?number(arCoverage.pending)+' 笔待复核':financeWhen)} icon={IconWallet} tint="cash" action="查回款流水" click={goCash}/>
   <KPI id="ob-late" label="已确认逾期应收" value={late.amount} detail={late.amount==null?financeMissing:(lateCount===null?'已核逾期余额':number(lateCount)+' 笔逾期')+(arCoverage.pending>0?' · '+number(arCoverage.pending)+' 笔待复核':' · '+financeWhen)} icon={IconAlertTriangle} tint={late.amount>0?'due':'neutral'} action="查逾期账单" click={goDue}/>
  </div>
  <div className="ob-charts"><StatusChart evidence={evidence}/><div className="ob-ad-area">
   {adsAllowed&&<button className="ob-ad-summary" type="button" onClick={goAds}><span>{adCapture(adsDay)?'千川全域消耗':'千川当日已报消耗'}</span><strong>{display(selectedAd.amount)}</strong><small>{adsDay} · {adCapture(adsDay)||adFoot}</small><IconArrowUpRight size={16} aria-hidden="true"/></button>}
   <BarChart {...{go}} rows={ad} day={adsDay} enabled={adsAllowed}/>
  </div></div>
  <section className="panel ob-table" aria-labelledby="ob-sheet">
   <header><div><h3 id="ob-sheet" tabIndex={-1}>经营一盘表</h3><p>{captured?'订单快照采集 '+captured+' · ':''}{financeNote}。各口径不可相加推算利润。</p></div><span className="ob-pill">来源可追溯</span></header>
   <div className="table-wrap"><table aria-label="销售、资金与广告来源及覆盖">
    <thead><tr><th>经营指标</th><th className="num">金额</th><th>统计范围 / 时点</th><th>数据来源</th><th>核对说明</th></tr></thead>
    <tbody>{controlRows.map((r,i)=><tr key={i}><th scope="row">{r.name}</th><td className="num ob-amount">{display(r.metric)}</td><td>{r.when}</td><td>{r.source}</td><td><strong>{r.state}</strong><small>{r.note}</small></td></tr>)}</tbody>
   </table></div>
  </section>
 </section>
}
