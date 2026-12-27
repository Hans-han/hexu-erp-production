import React,{useState} from 'react'
import {createPortal} from 'react-dom'
import {IconArrowUpRight,IconArrowLeft,IconChartBar,IconX} from '@tabler/icons-react'
import {money} from './ui.jsx'
import {useRead} from './liveApi.js'
import {matchesSelection} from './assistantIntent.js'
import {shift} from './rebateMath.js'
import {coverage} from './liveModel.js'
import {beijingToday} from './brandWeeks.js'
import './assistantBoard.css'

const Brief=React.lazy(()=>import('./Brief.jsx'))
const Ads=React.lazy(()=>import('./AssistantAds.jsx'))
const AgentBrand=React.lazy(()=>import('./AgentBrand.jsx'))
const cash=v=>Number.isSafeInteger(v)?money(v):'待核'

function OwnerReview({navigate,initial,ask}){
 const today=beijingToday()
 const [period,choose]=useState(initial)
 const yesterday=shift(today,-1)
 const evidence=useRead('/api/trade/orders?source=jackyun&view=evidence&scope=all&group=status&until='+today,{auto:true})
 const through=evidence.data?.end?.slice(0,10)
 const from=period===-1?through:period===0?today:shift(today,-period)
 const to=period===-1?through:period===0?today:yesterday
 const outOfDate=through&&to>through
 const request=useRead(through&&from<=through?'/api/local-stats?'+new URLSearchParams({view:'cockpit',from,to:outOfDate?through:to}):'',{auto:true})
 const d=request.data
 const ready=d?.finance&&d.start===from&&d.end===(outOfDate?through:to)&&!evidence.stale&&!request.error&&!request.stale
 const counts=d?.finance?.counts||{}
 const outstanding=(counts.difference||0)+(counts.missing||0)+(counts.review||0)
 return <div className="ac-owner">
  <header><h2>经营晨报</h2><div className="ac-toolbar">{[[0,'今天'],[1,'昨天'],[7,'近7个完整日'],[30,'近30个完整日']].map(([n,l])=><button key={n} aria-pressed={period===n} onClick={()=>choose(n)}>{l}</button>)}</div></header>
  <small>{from} 至 {to} · 按下单日看已完成订单 · {period?'北京时间':'今日尚未结束'}</small>
  {outOfDate&&<div className="ac-warning">吉客云仅更新至 {through}。{from>through?'所选日期缺单，未引用历史销售额。':'下方区间只汇总至 '+through+'。'}<button className="ac-chip" onClick={()=>choose(-1)}>查看 {through} 的历史晨报</button></div>}
  {evidence.loading||request.loading?<p role="status">正在核对业务来源…</p>:through&&from>through?<><div className="ac-stats">
    <div><small>{to} 全域已报小计</small><strong>{cash(coverage(to).knownSpend)}</strong></div>
    <div><small>完单销售额</small><strong>待同步</strong></div><div><small>可核毛利</small><strong>待同步</strong></div>
   </div>
   <div className="ac-actions"><button onClick={()=>ask(to+' 千川推广消耗前十')}>核对当日广告</button>
    <button onClick={()=>navigate({page:'structure'})}>检查采集范围</button>
    <button onClick={()=>navigate({page:'desk',work:{name:'sales-desk',initial:'pool',stage:'pending'}})}>当前待审申请</button>
   </div></>:!ready?<p className="ac-warning">该区间暂时无法核实，请检查数据覆盖或切换时间范围。</p>:<>
   <div className="ac-stats">{[['完单销售额',d.days?cash(d.sale):'待同步',(d.days??'待核')+' / '+d.expected+' 天'],['核价后净额',d.priced?cash(d.approved_net):'待核价',d.priced+' 行已核'],['可核毛利小计',d.profit_lines?cash(d.profit):'待核',d.profit_lines+' 行有成本'],['已报广告消耗',d.ads.days?cash(d.ads.spend):'待同步',d.ads.days+' / '+d.expected+' 天']].map(([k,v,n])=><div key={k}><small>{k}</small><strong>{v}</strong><small>{n}</small></div>)}</div>
   {(d.days!==d.expected||d.ads.days!==d.expected||d.missing>0)&&<p className="ac-warning">数据未齐。只汇总已知金额，未采日期不按零计算。销售额和广告消耗独立统计。</p>}
   <h3>优先核对</h3>
   <div className="ac-actions">{[
    ['待核价',d.days?d.unpriced+' 行':'订单待同步',{page:'trade',view:'pricing'}],
    ['销售与结算差异',d.days?outstanding+' 单 · 缺凭证不等于未回款':'订单待同步',{page:'suite',view:'match'}],
    ['未归属品牌的广告',d.ads.days?cash(d.ads.unmapped):'广告待同步',{page:'ads',view:'brands'}],
    ['销售归属',d.days?d.unassigned+' 行待核':'订单待同步',{page:'suite',view:'analysis'}],
    ['分仓负库存',d.stock?d.stock.negative+' 组 · '+d.stock.as_of:'库存待核',{page:'trade',view:'stock',status:'negative'}],
    ['开票池','查看当前待审核申请',{page:'desk',work:{name:'sales-desk',initial:'pool',stage:'pending'}}]
   ].map(([name,v,r])=><button key={name} onClick={()=>navigate(r,r.page==='ads'?to:undefined)}><strong>{name}</strong><small>{v}</small><IconArrowUpRight size={16}/></button>)}</div>
   <small>操作入口按当前权限打开业务页面，待办实时复核。库存与开票池为各自最新状态。</small>
   <div className="ac-toolbar"><button onClick={()=>ask(from+' 至 '+to+' 已完成订单按品牌销售额做柱状图')}>展开品牌表现</button><button onClick={()=>ask(to+' 千川推广消耗前十')}>查看期末广告客户</button><button onClick={()=>ask('开票预检')}>检查送审条件</button></div>
  </>}
 </div>
}
export function ActionList({actions,navigate}){
 const [q,setQ]=useState('')
 const shown=actions.filter(a=>(a.group+a.label+a.hint).includes(q.trim()))
 return <div className="ac-action-list">
  {actions.length>6&&<input type="search" aria-label="查找已授权操作" placeholder="查找已授权操作" value={q} onChange={e=>setQ(e.target.value)}/>}
  {!shown.length&&<small>没有找到可用的入口</small>}
  {shown.map((a,i)=><React.Fragment key={a.id}>
   {actions.length>6&&shown[i-1]?.group!==a.group&&<h4>{a.group}</h4>}
   <button onClick={()=>navigate(a.route)}><span>{a.label}<small>{a.hint}</small></span><IconArrowUpRight size={15}/></button>
  </React.Fragment>)}
 </div>
}

export default function AssistantBoard({result:r,session,ask,reviewBatch,navigate,docked,close,drill,previous,back,work,setWork,busy}){
 const host=docked?document.getElementById('assistant-board'):null
 const wide=host&&window.innerWidth>=1200
 const c=r?.card
 const review=matchesSelection(r)
 const body=<section className="ac-stage" aria-label="助手工作区">
  <header className="ac-title"><IconChartBar size={18}/> <b>{work?'订单处理':r.ad?'广告分析':r.owner!=null?'老板经营驾驶舱':'销售分析'}</b>
   {previous&&!work&&<button onClick={back}><IconArrowLeft size={15}/>上一步</button>}
   <button onClick={close}><IconX size={15}/>{work?'返回报表':'收起报表'}</button>
  </header>
  <React.Suspense fallback={<small role="status">正在读取工作区…</small>}>
   {work?<AgentBrand session={session} text={work.text} sourceReport={work.sourceReport} close={close}/>:
    r.ad?<Ads {...{session,navigate,ask}} query={r.ad}/>:
    r.owner!=null?<OwnerReview {...{navigate,ask}} initial={r.owner}/>:<>
     {c.coverage&&<div className="ac-scope">数据截至 {c.coverage.through}{c.coverage.expected!=null&&' · 覆盖 '+c.coverage.days+'/'+c.coverage.expected+' 天'}{c.coverage.missing>0&&' · '+c.coverage.missing+' 行缺金额'}</div>}
     {review&&<div className="ac-batch"><div><b>当前显示 {c.rows.length} 行</b><small>{c.total>c.rows.length?'仅处理报表预览范围，未显示的行不进入本次操作。':'提交前核对单号、金额、票种和抬头。'}</small></div>{reviewBatch&&<button disabled={busy} onClick={()=>reviewBatch(r)}>整单校对</button>}<button disabled={busy} onClick={()=>setWork({text:'核对',sourceReport:r})}>核价与开票申请</button></div>}
     <Brief result={r} session={session} onDrill={c.proof?i=>drill(r,i):null}/>
    </>}
  </React.Suspense>
 </section>
 return wide?createPortal(body,host):body
}
