// Render only renderer-owned primitives from the authorized ERP card.
// No formatting, CSS, HTML, callbacks, or links can be defined by the response.
const MAX_POINTS=48
const MAX_SAFE_VALUE=1e12
const cleanText=(value,max)=>typeof value==='string'&&value.length<=max&&!!value.trim()&&
 !/[\u0000-\u001f\u007f-\u009f]/.test(value)

export function normalizeAgentChart(chart){
 if(!chart||!['bar','line'].includes(chart.kind)||!cleanText(chart.label,60)||
    !Array.isArray(chart.points)||!chart.points.length||chart.points.length>MAX_POINTS)return null
 const points=[]
 for(const point of chart.points){
  if(!point||!cleanText(point.label,64)||
     !(point.value===null||Number.isFinite(point.value)&&Math.abs(point.value)<=MAX_SAFE_VALUE&&(point.value===0||Math.abs(point.value)>=1e-6)))return null
  points.push({label:point.label,value:point.value})
 }
 return points.some(p=>p.value!==null)?{kind:chart.kind,label:chart.label,points}:null
}

export function chartSegments(points){
 const segments=[]
 let run=[]
 for(const point of points){
  if(point.value===null){if(run.length)segments.push(run);run=[]}
  else run.push(point)
 }
 if(run.length)segments.push(run)
 return segments
}

export function agentChartScale(values){
 let min=0,max=0
 for(const value of values)if(value!==null){min=Math.min(min,value);max=Math.max(max,value)}
 if(min===max)max=1
 const spread=max-min,order=10**Math.floor(Math.log10(spread/4))
 const factor=[1,2,5,10].find(candidate=>candidate*order>=spread/4)??10
 const step=factor*order
 min=Math.floor(min/step)*step
 max=Math.ceil(max/step)*step
 const ticks=[]
 for(let i=0;i<7&&min+i*step<=max+step/10;i++)ticks.push(Number((min+i*step).toPrecision(12)))
 return {min,max,ticks,step}
}
