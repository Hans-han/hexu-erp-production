import React,{useState} from 'react'
import {useRead} from './liveApi.js'
import {number} from './ui.jsx'
import DistributionCustomers from './DistributionCustomers.jsx'
import './DistributionPage.css'

const rate=(n,total)=>total?(100*n/total).toFixed(2)+'%':'—'
const modes=[
 ['first','只取首单','每店取最早的订单，同一时间的订单一并留作样本。'],
 ['day','首日建档','只取首日同规格唯一实售价，包装待核时不套价。'],
 ['packs','首日核包装','假设首日包装和计量差异已逐项核实，后续仅复用同规格。'],
 ['rolling','每日补核','首日建档后，每晚核实同店、同库存商品且实售价一致的新规格，次日才复用。']
]

function strictResult(t){
 const held=t.measurement_lines
 return {...t,consistent:t.strict_consistent,matched_orders:t.strict_matched_orders,
  priced:t.priced-held,different:t.priced-held-t.strict_consistent,held}
}

function Trial(){
 const [choice,setMode]=useState('rolling')
 const [includeReviewed,allowReviewed]=useState(false)
 const {data,error,retry}=useRead('/api/local-distribution?replay=1')
 const mode=data&&!data[choice]?'day':choice
 const result=data?.[mode]
 if(error)return <p role="alert">历史试算未完成。<button type="button" onClick={retry}>重试</button></p>
 if(!result)return <p role="status">正在核对店铺历史…</p>
 if(!result.stores.length)return null
 const rolling=mode==='rolling', raw=result.totals
 const display=rolling&&!includeReviewed?strictResult:t=>t
 const t=display(raw)
 return <section className="panel dr-trial" aria-label="历史订单试算">
  <header><div><strong>历史试算</strong><small>{result.stores.length} 家店铺 · {number(t.orders)} 单 · {number(t.lines)} 行</small></div>
   <div className="dr-tabs" role="group" aria-label="选择试算方法">{modes.filter(([k])=>data[k]).map(([k,label])=>
    <button type="button" key={k} aria-pressed={mode===k} onClick={()=>{setMode(k);allowReviewed(false)}}>{label}</button>)}</div>
  </header>
  <div className="dr-results" aria-live="polite">
   {[[t.linked,'同店同交易方式'],[t.priced,'可带入参考价'],[t.consistent,'原单价格一致']].map(([n,caption])=>
    <div key={caption}><small>{caption}</small><strong>{rate(n,t.later)}</strong><small>{number(n)} / {number(t.later)} 行</small></div>)}
  </div>
  {rolling&&<div className="dr-rolling">
   <div>每天收工后补核，累计 <b>{number(includeReviewed?raw.extra_confirmed:raw.extra_safe)} 组</b>新规格次日生效。</div>
   {raw.repeat_groups>0&&<div>另有 {number(raw.repeat_groups)} 组同规格在不同日期、不同订单实售价一致，未计入上表。若逐组核实后次日再复用，严格口径可多覆盖 {number(raw.repeat_hits)} 行，同价率可达 {rate(raw.strict_consistent+raw.repeat_hits,raw.later)}。</div>}
   {raw.measurement_groups>0&&<>
    <div>{number(raw.measurement_groups)} 组计量差异影响 {number(raw.measurement_lines)} 行参考价。{includeReviewed?'本次假设差异已全部核实。':raw.measurement_lines>0?'若全部核实，同价率可达 '+rate(raw.consistent,raw.later)+'。':''}</div>
    <label><input type="checkbox" checked={includeReviewed} onChange={e=>allowReviewed(e.target.checked)}/>试算时包含人工核实的计量差异</label>
   </>}
  </div>}
  <div className="dr-notice">仅用历史实售价试算，不代表客户、结算主体或协议价已确认。结果不写入档案。</div>
  <details>
   <summary>查看各店结果及未匹配原因</summary>
   <p>{modes.find(([k])=>k===mode)[2]} 选取缺客户编号行数最多的店铺，假设样本中的店铺与交易方式已确认归属。排除建档样本 {number(t.seed)} 行，余下 {number(t.later_orders)} 单中有 {number(t.matched_orders)} 单全部行同价。</p>
   <div className="dr-scroll"><table><thead><tr>{['店铺','建档日','样本行','后续行','同店同类','有参考价','同价','同价率'].map(k=><th key={k}>{k}</th>)}</tr></thead>
    <tbody>{result.stores.map(display).map(s=><tr key={s.channel+'|'+s.account}><th>{s.account}<small>{s.channel}</small></th><td>{s.cutoff.slice(0,10)}</td>
     {[s.seed,s.later,s.linked,s.priced,s.consistent].map((n,i)=><td key={i}>{number(n)}</td>)}<td>{rate(s.consistent,s.later)}</td></tr>)}</tbody>
   </table></div>
   <p>未同价的 {number(t.later-t.consistent)} 行中，{number(t.missing)} 行缺同规格价格，{t.held>0&&number(t.held)+' 行计量待核，'}{number(t.blocked)} 行有售后或商品档案问题，{number(t.different)} 行需核对价差或包装，{number(t.later-t.linked)} 行未匹配交易方式或归属。</p>
  </details>
 </section>
}
export default function DistributionPage(props){
 return <DistributionCustomers {...props}><Trial/></DistributionCustomers>
}
