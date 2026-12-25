import React from 'react'
import {money} from './ui.jsx'
import {spendSummary,percent} from './adMonitorRows.js'
import './spendSummary.css'

const cash=value=>value==null?'待核':money(value)

export default function SpendSummary({entries,label}){
  const {standard,full,coverage,amount,first,quality,firstBps,qualityBps,fullFirst,fullQuality}=spendSummary(entries)
  const hasPartial=first==null&&(fullFirst!=null||fullQuality!=null)
  return <section className="spend-summary" aria-label="推广消耗与素材占比">
    <div className="between"><strong>{label} · 推广总消耗</strong><b>{cash(amount)}</b></div>
    {coverage<entries.length&&<small role="status">两类推广已报 {coverage} / {entries.length} 户，完整消耗和占比待核。</small>}
    <div className="spend-matrix">
      <small>推广类型</small><small>消耗合计</small><small>赠款消耗</small><small>非赠款消耗</small>
      {[[standard,'标准推广'],[full,'全域推广']].map(([part,name])=>
        <React.Fragment key={name}><span>{name}</span><b>{cash(part.total)}</b>
          <span>{cash(part.grant)}</span><span>{cash(part.paid)}</span>
        </React.Fragment>)}
    </div>
    <div className="spend-tags">
      {[[first,firstBps,'首发素材'],[quality,qualityBps,'优质素材']].map(([cost,bps,name])=>
        <div key={name}><small>{name}</small><strong>{cash(cost)}</strong>
          <span>{amount===0?'无消耗':bps==null?'占比待核':percent(bps)}</span></div>)}
    </div>
    {hasPartial&&<small>仅全域已核 · 首发 {cash(fullFirst)}，优质 {cash(fullQuality)}。待补齐标准推广后计算整体占比。</small>}
    <small>各类消耗为赠款与非赠款之和。素材占比按标准与全域的总消耗计算，双标签分别统计。{amount==null||first==null?'缺报不计为零。':''}</small>
  </section>
}
