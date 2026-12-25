import {test} from 'node:test'
import assert from 'node:assert/strict'
import {normalizeAgentChart,agentChartScale,chartSegments} from '../src/agentChart.js'

test('只接受授权卡片上的有界标签和数值，丢弃动态样式、HTML 与脚本属性',()=>{
 const spec=normalizeAgentChart({
  kind:'bar',label:'订单数（单）',points:[{label:'待审核',value:2,color:'red',onClick:'alert(1)'},{label:'审核中',value:0},{label:'未知',value:null}]
 })
 assert.deepEqual(spec,{kind:'bar',label:'订单数（单）',points:[
  {label:'待审核',value:2},{label:'审核中',value:0},{label:'未知',value:null}
 ]})
 for(const value of ['1',NaN,Infinity,false,1e13,Number.MIN_VALUE,{}]){
  assert.equal(normalizeAgentChart({kind:'bar',label:'值',points:[{label:'标签',value}]}),null)
 }
 assert.equal(normalizeAgentChart({kind:'iframe',label:'值',points:[{label:'标签',value:1}]}),null)
 assert.equal(normalizeAgentChart({kind:'line',label:'值',points:[{label:'标签',value:null}]}),null)
 assert.equal(normalizeAgentChart({kind:'line',label:'值',points:Array.from({length:49},()=>({label:'x',value:1}))}),null)
})

test('折线在缺失日期断开，真实的零点保留，负值坐标轴含零基线',()=>{
 const points=[{value:5},{value:null},{value:0},{value:2},{value:null}]
 assert.deepEqual(chartSegments(points).map(run=>run.map(p=>p.value)),[[5],[0,2]])
 const scale=agentChartScale([-4,3,null])
 assert.ok(scale.min<=-4&&scale.max>=3&&scale.ticks.includes(0)&&scale.ticks.length<=7)
 const zero=agentChartScale([0,null])
 assert.equal(zero.min,0)
 assert.ok(zero.max>0)
})
