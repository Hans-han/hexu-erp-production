import React,{useId} from 'react'
import {agentChartScale,chartSegments} from './agentChart.js'

const units=new Intl.NumberFormat('zh-CN',{maximumFractionDigits:3})
const axisUnits=new Intl.NumberFormat('zh-CN',{maximumFractionDigits:1,notation:'compact'})
const shownDate=text=>/^\d{4}-\d{2}-\d{2}$/.test(text)?text.slice(5):text
const short=(text,c=12)=>[...text].length>c?[...text].slice(0,c-1).join('')+'…':text
const valueText=value=>value===null?'缺失':units.format(value)
const summaryText=(label,points)=>label+'：'+points.map(p=>p.label+' '+valueText(p.value)).join('；')

function Bars({chart,uid}){
 const {label,points}=chart
 const {min,max,ticks}=agentChartScale(points.map(p=>p.value))
 const width=600,left=120,right=90,top=14,lineHeight=33,bottom=27,height=top+points.length*lineHeight+bottom
 const x=value=>left+(width-left-right)*(value-min)/(max-min)
 const base=x(0),baseline=height-bottom
 return <svg role="img" aria-label={label+'柱状图'} aria-describedby={uid+'-summary'}
             className="agent-viz-svg" viewBox={`0 0 ${width} ${height}`}>
  <desc id={uid+'-summary'}>{summaryText(label,points)}</desc>
  <defs><linearGradient id={uid+'-bar'}><stop offset="0" stopColor="var(--erp-green-action)"/><stop offset="100%" stopColor="var(--erp-green-chart)"/></linearGradient></defs>
  {ticks.map(tick=><g key={tick}>
   <line className={tick===0?'agent-viz-zero':'agent-viz-grid'} x1={x(tick)} x2={x(tick)} y1={top} y2={baseline}/>
   <text className="agent-viz-tick" textAnchor="middle" x={x(tick)} y={baseline+18}>{axisUnits.format(tick)}</text>
  </g>)}
  {points.map((point,index)=>{
   const y=top+lineHeight*(index+0.5),value=point.value,edge=x(value??0)
   return <g key={index}>
    <title>{point.label}：{valueText(value)}</title>
    <text className="agent-viz-category" x={left-10} y={y} textAnchor="end" dominantBaseline="middle">{short(point.label,10)}</text>
    {value!==null&&(value===0
      ? <circle className="agent-viz-marker" cx={base} cy={y} r={3}/>
      : <rect x={Math.min(edge,base)} y={y-8.5} width={Math.abs(edge-base)} height={17} rx={4} fill={`url(#${uid}-bar)`}/>)}
    <text className={'agent-viz-amount'+(value===null?' agent-viz-missing':'')} x={width-right+12}
     y={y} dominantBaseline="middle">{valueText(value)}</text>
   </g>
  })}
 </svg>
}
function Trend({chart,uid}){
 const {label,points}=chart
 const {min,max,ticks}=agentChartScale(points.map(p=>p.value))
 const width=600,height=252,left=64,right=22,top=15,bottom=40
 const start=left,end=width-right,baseline=height-bottom
 const x=index=>points.length===1?(start+end)/2:start+(end-start)*index/(points.length-1)
 const y=value=>top+(baseline-top)*(max-value)/(max-min)
 const series=points.map((point,index)=>({...point,x:x(index)}))
 const showEvery=Math.max(1,Math.ceil(points.length/6))
 return <svg role="img" aria-label={label+'折线图'} aria-describedby={uid+'-summary'}
             className="agent-viz-svg" viewBox={`0 0 ${width} ${height}`}>
  <desc id={uid+'-summary'}>{summaryText(label,points)}</desc>
  {ticks.map(tick=><g key={tick}>
   <line className={tick===0?'agent-viz-zero':'agent-viz-grid'} x1={start} x2={end} y1={y(tick)} y2={y(tick)}/>
   <text className="agent-viz-tick" textAnchor="end" x={start-10} y={y(tick)+4}>{axisUnits.format(tick)}</text>
  </g>)}
  {chartSegments(series).map((run,index)=><polyline key={index} className="agent-viz-line"
   points={run.map(p=>p.x+','+y(p.value)).join(' ')}/>)}
  {series.map((point,index)=><g key={index}>
   <title>{point.label}：{valueText(point.value)}</title>
   {point.value!==null&&<circle className="agent-viz-marker" cx={point.x} cy={y(point.value)} r={points.length>28?2:3.6}/>}
   {(index===points.length-1||index%showEvery===0&&points.length-index>Math.max(1,showEvery-1))&&
   <text className="agent-viz-tick" x={point.x} y={baseline+22} textAnchor={index===0?'start':index===points.length-1?'end':'middle'}>{short(shownDate(point.label),9)}</text>}
  </g>)}
 </svg>
}
export default function AgentChart({chart}){
 const uid=useId().replace(/[^a-zA-Z0-9_-]/g,'')
 const missing=chart.points.filter(point=>point.value===null).length
 return <figure className="agent-viz">
  <figcaption>{chart.label}{missing>0&&<span>{missing} 项缺失，不按 0 计算</span>}</figcaption>
  <div className="agent-viz-scroll">{chart.kind==='line'?<Trend chart={chart} uid={uid}/>:<Bars chart={chart} uid={uid}/>}</div>
 </figure>
}
