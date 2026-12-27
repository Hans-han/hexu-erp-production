import React,{useState} from 'react'
import {IconChartBar,IconTable} from '@tabler/icons-react'
import {Button,Tag} from './ui.jsx'
import AgentChart from './AgentChart.jsx'
import {normalizeAgentChart} from './agentChart.js'

function cell(card,value,index){
 if(value===null||value===undefined)return <span className="agent-empty">—</span>
 if((card.kind==='spend'&&index===2)||(card.kind==='cost'&&index===0))
  return <span className="agent-number">{(value/100).toLocaleString('zh-CN',{minimumFractionDigits:2,maximumFractionDigits:2})}</span>
 if(['有数据','未同步','未到日期','已发货','待发货'].includes(value))
  return <Tag tone={value==='未同步'||value==='待发货'?'amber':value==='未到日期'?'gray':'green'}>{value}</Tag>
 return value
}
function SpendChart({rows}){
 const maximum=Math.max(1,...rows.filter(r=>Number.isFinite(r[2])).map(r=>r[2]))
 return <ol className="agent-chart" aria-label="逐日消耗图">
  {rows.map(([day,week,cents,status])=><li key={day}>
   <span>{week}</span>
   <meter aria-label={week+'消耗'} min={0} max={maximum} value={cents??0}
     className={cents===null?'agent-bar-missing':''} aria-hidden={cents===null}/>
   <span className="agent-number">{cents===null?status:`¥${(cents/100).toFixed(2)}`}</span>
  </li>)}
 </ol>
}

export default function AgentResult({card,preferChart=false}){
 const chart=normalizeAgentChart(card?.chart)
 const chartable=!!chart||card?.kind==='spend'
 const [selection,select]=useState(null)
 const defaultView=chartable&&(preferChart||chart&&card.chart.default===true)?'chart':'table'
 const view=selection&&selection.card===card?selection.view:defaultView
 function setView(next){select({card,view:next})}
 if(!card?.columns||!card.rows)return null
 const showChart=chartable&&view==='chart'
 return <section className="agent-result" aria-label={card.title}>
  <div className="agent-result-head">
   <div><h4>{card.title}</h4><small>{card.source||'本机 ERP · 只读'}</small></div>
   {chartable&&<div className="agent-viewbuttons" aria-label="结果视图">
    <Button kind={view==='table'?'soft':'plain'} aria-pressed={!showChart} onClick={()=>setView('table')}><IconTable size={15}/>表格</Button>
    <Button kind={view==='chart'?'soft':'plain'} aria-pressed={showChart} onClick={()=>setView('chart')}><IconChartBar size={15}/>图表</Button>
   </div>}
  </div>
  {card.metrics?.length>0&&<dl className="agent-metrics">{card.metrics.map(([label,value])=><div key={label}><dt>{label}</dt><dd>{value}</dd></div>)}</dl>}
  {card.filter&&<p className="agent-filter"><Tag tone="info">{card.filter}</Tag></p>}
  {showChart?(chart?<AgentChart chart={chart}/>:<SpendChart rows={card.rows}/>):<div className="agent-table-scroll">
   <table aria-label={card.title}>
    <thead><tr>{card.columns.map(key=><th key={key} scope="col">{key}</th>)}</tr></thead>
    <tbody>{card.rows.length?card.rows.map((row,i)=><tr key={i}>{row.map((value,j)=><td key={j}>{cell(card,value,j)}</td>)}</tr>):
     <tr><td colSpan={card.columns.length}>没有符合条件的记录</td></tr>}</tbody>
   </table>
  </div>}
 </section>
}
