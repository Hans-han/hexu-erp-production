import React from 'react'
import {IconArrowUpRight,IconChartBar,IconWallet,IconSpeakerphone,IconPackages,IconCircleFilled} from '@tabler/icons-react'
import {Button,money,number} from './ui.jsx'
import {orderStatus} from './OrderSource.jsx'
import {coverage,overviewCost} from './liveModel.js'
import {dates} from './liveReporting.js'
import {adsEvidence,financeEvidence,financeRowCoverage,safeAmount} from './ownerBoardData.js'
import './ownerOverview.css'

const display=v=>safeAmount(v)===null?'待核实':money(v)
const stamp=(value)=>value?.slice(0,10)
const adsDayName=day=>day.slice(5).replace('-','/')
const coverageLabel=(n,t)=>t?n+' / '+t+' 个来源有金额':'未见可核金额'
const billLabel=g=>[Number.isSafeInteger(g.known)&&Number.isSafeInteger(g.count)?'已确认本金 '+number(g.known)+' / '+number(g.count)+' 笔':'',Number.isSafeInteger(g.pending)?'待确认／复核 '+number(g.pending)+' 笔':''].filter(Boolean).join(' · ')
const salesStatus=(p)=>p.loading?'读取中':p.error?'读取失败':p.data?.state==='stale'?'历史快照':p.data?.state==='ready'?'已核快照':'无有效快照'
const financeStatus=s=>({ready:'吉客云财务快照已接入',stale:'吉客云财务快照过期',error:'吉客云财务读取失败',restricted:'仅内部应收来源',unconfigured:'未接入吉客云财务快照'})[s]||'吉客云财务来源未确认'

function KPI({label,value,detail,icon:Icon,tint,click}) {
 return <button type="button" className={'ob-kpi ob-'+tint} onClick={click}>
  <span className="ob-kpi-label"><span className="ob-icon"><Icon size={18}/></span>{label}<IconArrowUpRight size={14} className="ob-arrow"/></span>
  <strong>{display(value)}</strong><small>{detail}</small>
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

export default function OwnerOverview({session,day,adsDay=day,evidence,pool,go,openDesk}) {
 if(session.role!=='admin')return null
 const adsAllowed=session.agent_feed===true
 const datesShown=dates(adsDay,7)
 const ad=datesShown.map(d=>({day:d,...(adsAllowed?adsEvidence(overviewCost(d),coverage(d)):adsEvidence(null,null))}))
 const selectedAd=ad.at(-1)
 const orders=evidence.data?.summary
 const complete=evidence.data?.completed
 const start=stamp(evidence.data?.start), end=stamp(evidence.data?.end), captured=stamp(evidence.data?.observed_at)
 const window=start&&end?start+' 至 '+[day,end].sort()[0]:'未取得快照区间'
 const groups=Array.isArray(pool.data?.groups)?pool.data.groups:[]
 const rec=financeEvidence(groups,'received'), bal=financeEvidence(groups,'balance')
 const arCoverage=financeRowCoverage(groups)
 const amountDetail=(metric)=>[billLabel(arCoverage)||coverageLabel(metric.coverage,metric.total),financeWhen].join(' · ')
 const asof=stamp(pool.data?.today)
 const financeNote=financeStatus(pool.data?.source?.state)
 const financeWhen=asof?'截至 '+asof:'时点待核'
 const goOrder=()=>go({page:'trade',view:'orders'}), goCash=()=>go({page:'suite',view:'ledger'}), goDue=()=>openDesk('collection-desk',{initial:'unpaid'}),goAds=()=>go({page:'ads',view:'accounts'},adsDay)
 const adState=selectedAd.amount===null?'无可核金额':selectedAd.full?'本日可见账户均已报':'部分已报，非全盘'
 const adFoot=adsAllowed&&selectedAd.accounts?number(selectedAd.received)+' / '+number(selectedAd.accounts)+' 户已报':'尚无账户日报'
 const controlRows=[
  {name:'商品销售金额',metric:orders?.sale_cents,when:window,source:'吉客云销售原单',state:salesStatus(evidence),note:'含未完成订单，不等于回款'},
  {name:'已完成销售金额',metric:complete?.sale_cents,when:window,source:'吉客云完成状态',state:salesStatus(evidence),note:'仅状态为已完成的订单行，不等于回款'},
  ...groups.flatMap(g=>[
   {name:'已登记净回款',metric:g.received,when:financeWhen,source:g.origin,state:billLabel(g)||coverageLabel(safeAmount(g.received)===null?0:1,1),note:'已登记收款减已登记退款；非银行总入账'},
   {name:'可催未收',metric:g.balance,when:financeWhen,source:g.origin,state:billLabel(g)||coverageLabel(safeAmount(g.balance)===null?0:1,1),note:safeAmount(g.late_amount)!==null?'其中逾期 '+money(g.late_amount):'逾期金额待核'},
  ]),
  ...(!groups.length?[{name:'应收与回款',metric:null,when:financeWhen,source:'应收池',state:pool.loading?'读取中':pool.error?'读取失败':'没有已登记金额',note:financeNote}]:[]),
  {name:'千川已报消耗',metric:selectedAd.amount,when:adsDay,source:'千川账户日报',state:adState,note:adFoot},
 ]
 return <section className="ob-main" aria-label="经营总盘">
  <div className="ob-hero"><div>
   <div className="ob-eyebrow"><IconChartBar size={18}/> 管理员 · 经营概览</div>
   <h1>经营总盘</h1>
   <p>在同一页看订单、回款和广告。每项金额保留自己的来源和截止日。</p>
  </div><div className="ob-hero-links">
   <Button kind="soft" onClick={()=>go({page:'finance'})}>财务总览</Button>
   <Button kind="primary" onClick={goOrder}>查看销售单 <IconArrowUpRight size={15}/></Button>
  </div></div>
  <div className="ob-kpis">
   <KPI label="已完成销售" value={complete?.sale_cents} detail={complete?number(complete.orders)+' 单 · '+salesStatus(evidence):salesStatus(evidence)} icon={IconPackages} tint="sale" click={goOrder}/>
   <KPI label="已登记净回款" value={rec.amount} detail={amountDetail(rec)} icon={IconWallet} tint="cash" click={goCash}/>
   <KPI label="可催未收" value={bal.amount} detail={amountDetail(bal)} icon={IconWallet} tint="due" click={goDue}/>
   {adsAllowed?<KPI label="千川当日已报消耗" value={selectedAd.amount} detail={adsDay+' · '+adFoot} icon={IconSpeakerphone} tint="ads" click={goAds}/>:null}
  </div>
  <div className="ob-charts"><StatusChart evidence={evidence}/><BarChart {...{go}} rows={ad} day={adsDay} enabled={adsAllowed}/></div>
  <section className="panel ob-table" aria-labelledby="ob-sheet">
   <header><div><h3 id="ob-sheet">经营一盘表</h3><p>{captured?'订单快照采集 '+captured+' · ':''}{financeNote}。各口径不可相加推算利润。</p></div><span className="ob-pill">来源可追溯</span></header>
   <div className="table-wrap"><table aria-label="销售、资金与广告来源及覆盖">
    <thead><tr><th>经营指标</th><th className="num">金额</th><th>统计范围 / 时点</th><th>数据来源</th><th>核对说明</th></tr></thead>
    <tbody>{controlRows.map((r,i)=><tr key={i}><th scope="row">{r.name}</th><td className="num ob-amount">{display(r.metric)}</td><td>{r.when}</td><td>{r.source}</td><td><strong>{r.state}</strong><small>{r.note}</small></td></tr>)}</tbody>
   </table></div>
  </section>
 </section>
}
