import React,{useMemo,useState} from 'react'
import {IconChevronRight} from '@tabler/icons-react'
import {money,shortDate} from './ui.jsx'
import {FIRST_DAY,spend,shift} from './model.js'
import {completeSum,spendDifference} from './adRunway.js'
import {useRead} from './liveApi.js'
import {percent} from './adMonitorRows.js'
import AdMaterials,{materialURL} from './AdMaterials.jsx'
import {materialDays,materialList} from './adMaterialRows.js'
import {boardMetrics,fullHistory,rankedSpend,incompleteRoster} from './adBoard.js'

const labels={full:'全域推广',amount:'推广总消耗',grant:'赠款消耗',paid:'非赠款消耗',first:'首发素材',quality:'优质素材'}
const materialMetric=key=>key==='first'||key==='quality'
const fullMetric=key=>key==='first'?'fullFirst':'fullQuality'
function materialCoverage(metrics,key,isFull){
 const {known}=metrics.evidence[key]
 const expected=isFull?metrics.fullExpected:metrics.combinedExpected
 return metrics.rosterGap?'已核 '+known+' 户；名单不完整':
  known+' / '+expected+' 户已核（不含已确认零消耗户）'
}
const cash=value=>value==null?'待核':money(value)
const ratio=(value,total)=>total===0?'无消耗':percent(value)||'未算占比'
function evidenceLabel(metrics,key,value){
 if(value!=null)return money(value)
 const {known,subtotal}=metrics.evidence[key]
 if(known&&subtotal!==null)return money(subtotal)+'（已核小计）'
 return '未取得'
}
function evidenceCaption(metrics,key){
 const {known}=metrics.evidence[key]
 return known?(metrics.rosterGap?'已核 '+known+' 户；名单不完整':'仅 '+known+' / '+metrics.expected+' 户已核；非完整合计'):'暂无可用来源'
}

function FullTrend({rows,day,setDay,n,update}){
  const [hover,highlight]=useState('')
  const data=useMemo(()=>fullHistory(rows,day,n,spend),[rows,day,n])
  const focus=data.find(d=>d.date===hover)
  const max=Math.max(1,...data.flatMap(d=>[d.current,d.prior]))
  const previous=focus?focus.prior:completeSum(data.map(d=>d.prior))
  const current=focus?focus.current:completeSum(data.map(d=>d.current))
  const difference=spendDifference(current,previous)
  const tickEvery=n===7?1:n===14?2:5
  return <div className="ab-chart">
    <div className="between"><h3>全域消耗趋势</h3>
      <div className="seg" role="group" aria-label="趋势时间范围">
        {[7,14,30].map(days=><button type="button" key={days} aria-pressed={n===days}
          onClick={()=>update({trendDays:days})}>近 {days} 天</button>)}
      </div>
    </div>
    <div className="ab-legend">
      <span>{focus?shortDate(focus.date):'本期'} <b>{money(current)}</b></span>
      <span>{focus?shortDate(focus.priorDate):'上期'} <b>{money(previous)}</b></span>
      {difference!=null&&<b className={difference<0?'fall':'rise'}>{difference>0?'+':''}{money(difference)}</b>}
    </div>
    <div className="ab-bars" onMouseLeave={()=>highlight('')} role="group" aria-label="点击日期查看当日投放">
      {data.map(({date,priorDate,current,prior},i)=>
        <button key={date} type="button" disabled={date<FIRST_DAY}
          aria-label={date+' 全域 '+money(current)+'，对比 '+priorDate+' '+money(prior)}
          onMouseEnter={()=>highlight(date)} onFocus={()=>highlight(date)} onBlur={()=>highlight('')} onClick={()=>setDay(date)}>
          {[prior,current].map((v,j)=>v==null?<i key={j} className="ab-missing"/>:
            <i key={j} style={{height:v/max*100+'%'}}/>)}
          {(i===n-1||i%tickEvery===0&&i<=n-1-tickEvery)&&
            <small className={i===0||i===n-1||i===Math.floor(n/2/tickEvery)*tickEvery?'ab-tick':''}>{shortDate(date)}</small>}
        </button>)}
    </div>
    <small>按所选账户对比前 {n} 天。虚线表示缺报或归属变化，点击日期查看明细。</small>
  </div>
}

function Composition({metrics,metric,day,officialMaterial}){
  const {split}=metrics
  const tags=materialMetric(metric)
  const key=metric==='amount'?'total':metric
  const bars=['first','quality'].map(k=>[k,labels[k],metrics[k],ratio(split[k+'Bps'],metrics.amount)])
  const total=tags?metrics.amount:metrics[metric]
  if(!tags)return <div className="ab-chart">
    <div className="between"><h3>{labels[metric]}构成</h3><small>{shortDate(day)} · {evidenceLabel(metrics,metric,total)}</small></div>
    <div className="ab-matrix" aria-label="推广类型和资金来源交叉核对">
      {['推广类型','合计','赠款','非赠款'].map((title,i)=>
        <small key={title} className={i===['','total','grant','paid'].indexOf(key)?'ab-active':''}>{title}</small>)}
      {[[split.standard,'标准'],[split.full,'全域'],[{total:metrics.amount,grant:metrics.grant,paid:metrics.paid},'合计']].map(([r,label])=>
        <React.Fragment key={label}><span>{label}</span>
          {['total','grant','paid'].map(k=>{
            const field=label==='合计'?(k==='total'?'amount':k):
              (label==='标准'?'standard':'full')+k[0].toUpperCase()+k.slice(1)
            return <span key={k} className={key===k?'ab-active':''}
              title={r[k]==null?evidenceCaption(metrics,field):undefined}>{evidenceLabel(metrics,field,r[k])}</span>
          })}
        </React.Fragment>)}
    </div>
    <small>标准与全域相加得推广总消耗。已核小计不代表全部；缺报不补零。</small>
  </div>
  return <div className="ab-chart">
    <div className="between"><h3>素材消耗占比</h3>
      <small>{shortDate(day)} · 推广总消耗 {evidenceLabel(metrics,'amount',total)}</small></div>
    <div className="ab-breakdown">{bars.map(([key,name,value,share])=>
      <div key={name}><div className="between"><span>{name}</span><b>{evidenceLabel(metrics,key,value)} {value!=null?share:''}</b></div>
        {total>0&&value!=null&&<div className="ab-track"><i style={{width:100*value/total+'%'}}/></div>}
        {value==null&&metrics.evidence[key].known>0&&<small>{materialCoverage(metrics,key,false)}</small>}
        {value==null&&metrics.evidence[fullMetric(key)].subtotal!=null&&<small>
          仅全域 {money(metrics.evidence[fullMetric(key)].subtotal)} · {materialCoverage(metrics,fullMetric(key),true)}
        </small>}
      </div>)}</div>
    {officialMaterial(metric)}
    <small>{total==null?'缺完整消耗明细，不计算占比。':'两个标签可重叠，各自除以推广总消耗。'}
      {split.overlap!=null&&<> 同时命中 {cash(split.overlap)}。</>}</small>
  </div>
}

function Ranking({groups,metric,day,byAccount,onDrill}){
  const known=rankedSpend(groups,metric)
  const pending=groups.filter(g=>g.metrics[metric]==null).length
  const unit=byAccount?'账户':'客户'
  return <div className="ab-ranking">
    <div className="between"><h3>{unit}排行</h3>
      <small>{shortDate(day)} · {labels[metric]}{metric==='first'||metric==='quality'?'消耗':''}</small></div>
    {!known.length?<p className="sub">{pending?'暂无已核实的正消耗':'所选范围无消耗'}</p>:
      known.map(({item,metrics},index)=>
        <button key={item.id} type="button" onClick={()=>onDrill(item)}
          aria-label={(byAccount?'查看账户日耗 ':'筛选客户 ')+item.name+' '+item.id+' '+money(metrics[metric])}>
          <small>{index+1}</small>
          <span title={item.name}>{item.name}</span><b>{money(metrics[metric])}</b><IconChevronRight size={14}/>
          <i style={{width:100*metrics[metric]/known[0].metrics[metric]+'%'}}/>
        </button>)}
    {pending>0&&<small>{pending} 个{unit}待核，暂不排名</small>}
  </div>
}

function DailyBusiness({company,day,rows,metrics,groups}){
  const partial=rows.length!==company.accounts.length
  const url=partial?'':'/api/ad-monitor?'+new URLSearchParams({kind:'business',day,company_id:company.id})
  const {data,loading,error,stale}=useRead(url,{auto:true})
  const issue=partial?'请查看该客户的全部账户后再对照销售数据':loading?'正在核对销售和投放数据…':
    error||stale||!data||data.day!==day||data.company_id!==company.id?'经营数据待核':
    data.reason||(metrics.paid==null||data.paid!==metrics.paid||
      !data.accounts||Object.keys(data.accounts).length!==groups.length||
      groups.some(g=>data.accounts[g.item.id]!==g.metrics.paid)?'账户或消耗已更新，请等待核对':'')
  if(issue)return <div className="ab-finance" role="status"><small>同日经营对照 · {issue}</small></div>
  return <section className="ab-finance" aria-label="同日经营对照">
    <div className="between"><strong>{company.name} · 同日经营对照</strong>
      <small>{day} 下单 · 已核 {data.orders} 单 / {data.lines} 行</small></div>
    <div className="ab-return">
      <div><small>销售净额</small><b>{money(data.net)}</b></div>
      <div><small>投放前预计毛利</small><b>{money(data.margin)}</b></div>
      <div><small>非赠款消耗</small><b>{money(data.paid)}</b></div>
      <div><small>毛利 / 非赠款</small><b>{data.paid>0?(data.margin/data.paid).toFixed(2)+' 倍':'无非赠款消耗'}</b></div>
    </div>
    <small>毛利已扣供货、平台手续费、运费、包装及其他成本。按同客户同日对照，未确认订单由广告带来。</small>
  </section>
}

export default function AdBoard({rows,companies,day,setDay,watch,isToday,balances,accounts,directory,update,onAccount,canCompare,localEvidence}){
  const [compact,setCompact]=useState(false)
  const evidenceScope=Boolean(localEvidence&&canCompare&&watch&&!accounts&&!directory.customer&&!directory.q?.trim()&&!directory.activeOnly)
  const fetched=useRead(evidenceScope?materialURL(day):'')
  const snapshot=fetched.data
  const official=evidenceScope&&!fetched.stale&&snapshot?.day===day&&snapshot.state==='ready'&&
    snapshot.scope==='fangzhou_video_library'&&Number.isSafeInteger(snapshot.accounts)&&snapshot.accounts>0?snapshot:null
  const latestLibraryDay=materialDays(fetched.stale?null:snapshot,day)[0]
  const verifiedLibrary=useMemo(()=>materialList(official,day,rows),[official,day,rows])
  const showLibrary=key=>materialMetric(key)&&metrics[key]==null&&!metrics.evidence[key].known&&
    verifiedLibrary&&official[key+'_rows']>0
  function materialLink(key){
    const count=official?.[key+'_rows']
    if(verifiedLibrary&&count>0){
      const pct=official.promotion_reference?.[key+'_bps']
      const caption=Number.isSafeInteger(pct)&&pct>=0&&pct<=10000&&metrics.amount===official.promotion_reference.total_cents?
        ' · 参考占比 '+(pct/100).toFixed(2)+'%':''
      return showLibrary(key)?'方舟小计 · '+count+' 条'+caption:'查看方舟 '+count+' 条'
    }
    if(latestLibraryDay&&latestLibraryDay!==day)return '查看方舟 · '+shortDate(latestLibraryDay)
    return '查看素材明细'
  }
  function officialMaterial(key){
    if(!official)return null
    const cents=official[key+'_cents'],count=official[key+'_rows']
    if(!Number.isSafeInteger(cents)||cents<0||!Number.isSafeInteger(count)||count<0)return null
    return <small>{metrics[key]==null?'方舟素材库小计（非 '+rows.length+' 户全量）':'方舟素材库小计（独立参考）'} {money(cents)}
      {' · '+count+' 条素材记录，库内 '+official.accounts+' 户'}。口径未对齐，不计入占比。</small>
  }
  const requested=watch?directory.adMetric||'full':'full'
  const absent=new Set(companies.filter(c=>incompleteRoster(c,day,spend)).map(c=>c.id))
  const summarize=(list,missing=false)=>boardMetrics(list,day,balances,isToday,spend,missing)
  const metrics=summarize(rows,absent.size>0)
  const visible=Object.keys(labels).filter(k=>k==='full'||materialMetric(k)||metrics.evidence[k].known>0)
  const metric=visible.includes(requested)?requested:'full'
  const components=[
    ['standardTotal','标准推广','amount'],['fullGrant','全域赠款','grant'],
    ['standardGrant','标准赠款','grant'],['fullPaid','全域非赠款','paid'],['standardPaid','标准非赠款','paid'],
  ].filter(([key,,aggregate])=>metrics[aggregate]==null&&metrics.evidence[key].subtotal!=null)
  const byAccount=accounts||!!directory.customer||companies.length===1
  const groups=byAccount?rows.map(item=>({item,metrics:summarize([item])})):
    companies.map(item=>({item,metrics:summarize(item.matches,absent.has(item.id))}))
  const yesterday=shift(day,-1)
  const delta=spendDifference(metrics.full,completeSum(rows.map(a=>a.mismatch?null:spend(a.id,yesterday))))
  const notes={full:isToday&&evidenceScope&&official?.promotion_reference?'今日快照 · 非全天':delta==null?'缺上日可比完整数据':'较上日 '+(delta>0?'+':'')+money(delta),
    amount:metrics.split.standard.total===null?'标准推广仅部分可核':'标准 '+money(metrics.split.standard.total),
    grant:'标准及全域赠款合计',paid:'标准及全域非赠款合计',
    first:'占全推广 '+ratio(metrics.split.firstBps,metrics.amount),quality:'占全推广 '+ratio(metrics.split.qualityBps,metrics.amount)}
  return <section className="ab-board" aria-label="千川投放看板">
    <div className="hx-board-head"><h2>投放概览</h2><span>{day} · {rows.length} 个账户</span>
     <button type="button" aria-expanded={!compact} onClick={()=>setCompact(!compact)}>{compact?'展开图表':'收起图表'}</button></div>
    {watch&&<div className="ab-metrics" style={{'--ab-count':visible.length}} role="group" aria-label={day+' 推广指标'}>
      {visible.map(key=>
        <button key={key} type="button" aria-pressed={metric===key} onClick={()=>{setCompact(false);update({adMetric:key})}}>
          <span>{labels[key]}</span><strong>{showLibrary(key)?money(official[key+'_cents']):evidenceLabel(metrics,key,metrics[key])}</strong>
          {materialMetric(key)?(metrics[key]!=null?<small>{metrics.amount===0?'已核无消耗':notes[key]}</small>:
            metrics.evidence[key].known>0?<small>已核 {metrics.evidence[key].known} 户</small>:null):
            <small>{metrics[key]==null?evidenceCaption(metrics,key):notes[key]}</small>}
          {evidenceScope&&materialMetric(key)&&<small className="am-view">{materialLink(key)} <IconChevronRight size={13}/></small>}
        </button>)}
    </div>}
    {watch&&components.length>0&&<div className="ab-verified-components" aria-label="分渠道已核数据">
      {components.map(([key,label])=>{
        const {known,subtotal}=metrics.evidence[key]
        return <span key={key}>{label} <b>{money(subtotal)}</b><small> · {metrics.rosterGap?'已核 '+known+' 户；名单不完整':known+' / '+metrics.expected+' 户已核'}</small></span>
      })}
    </div>}
    {watch&&absent.size>0&&<small className="ab-coverage" role="status">
      {absent.size} 家客户存在账户缺报、停用或归属待核，完整合计待核。趋势仅含已列账户。
    </small>}
    {watch&&metrics.split.coverage>0&&metrics.split.coverage<rows.length&&<small className="ab-coverage" role="status">
      标准与全域两项同时可核 {metrics.split.coverage} / {rows.length} 户；部分金额仅列已核小计。
    </small>}
    {evidenceScope&&materialMetric(metric)&&!compact&&<AdMaterials key={day} {...{fetched,day,metric,rows}}/>}
    <div className="ab-body" hidden={compact||Boolean(verifiedLibrary&&materialMetric(metric)&&official.promotion_reference&&metrics[metric]==null)}>
      {metric==='full'?<FullTrend {...{rows,day,setDay,update}} n={directory.trendDays||7}/>:
        <Composition {...{metrics,metric,day,officialMaterial}}/>}
      <Ranking {...{metric,day,groups,byAccount}} onDrill={item=>byAccount?onAccount(item):update({customer:item.id})}/>
    </div>
    {watch&&canCompare&&(directory.customer&&companies.length===1?
      <DailyBusiness company={companies[0]} {...{day,rows,metrics,groups}}/>:
      <div className="ab-finance"><small>选择单个客户，可对照当日核价毛利与非赠款消耗。</small></div>)}
  </section>
}
