import assert from 'node:assert/strict'
import test from 'node:test'
import {createRequire} from 'node:module'
import {readFileSync} from 'node:fs'
import {transformSync} from 'esbuild'
import React,{act} from 'react'
import {createRoot} from 'react-dom/client'
import {JSDOM} from 'jsdom'
import {materialDays,materialList,materialMatches} from '../src/adMaterialRows.js'
import {beijingToday} from '../src/brandWeeks.js'

// Load the real tab and material list with a deterministic, read-only day source.
function component(filename,modules){
  const code=transformSync(readFileSync(new URL('../src/'+filename,import.meta.url),'utf8'),{loader:'jsx',format:'cjs'}).code
  const mod={exports:{}}
  const localRequire=createRequire(import.meta.url)
  new Function('module','require',code)(mod,key=>key.startsWith('.')?modules[key]||{}:localRequire(key))
  return mod.exports
}

test('素材明细优先北京时间今天，缺报不自动显示昨天，主动选择后才显示历史',async()=>{
  const yesterday='2026-12-26',today='2026-12-27'
  const ready={day:yesterday,state:'ready',scope:'fangzhou_video_library',accounts:1,
    first_rows:1,quality_rows:0,first_cents:80,quality_cents:0,overlap_cents:0,overlap_rows:0,
    captured_at:'2026-12-26T10:00:01+08:00',available_days:[yesterday],
    rows:[{material_id:'123',account_id:'11',first:true,quality:false,cost_cents:80}]}
  let latest={state:'missing',day:today,available_days:[yesterday]}
  const calls=[]
  function useRead(url){
    if(!url)return {}
    const date=new URL(url,'http://localhost').searchParams.get('day')
    calls.push(date)
    assert.ok(date===today||date===yesterday)
    return {data:date===today?latest:ready}
  }
  const modules={'./liveApi.js':{useRead},'./brandWeeks.js':{beijingToday},'./liveModel.js':{accountsOn:()=>[]},
    './adMaterialRows.js':{materialList,materialMatches,materialDays},
    './ui.jsx':{Button:'button',Tag:'span',Tabs:()=>null,money:value=>String(value)}}
  modules['./AdMaterials.jsx']=component('AdMaterials.jsx',modules)
  const {AdReports}=component('Ads.jsx',modules)
  const dom=new JSDOM('<main></main>',{pretendToBeVisual:true})
  const before={window:globalThis.window,document:globalThis.document,IS_REACT_ACT_ENVIRONMENT:globalThis.IS_REACT_ACT_ENVIRONMENT}
  Object.assign(globalThis,{window:dom.window,document:dom.window.document,IS_REACT_ACT_ENVIRONMENT:true})
  const query=s=>dom.window.document.querySelector(s)
  const root=createRoot(query('main'))
  const render=()=>act(async()=>root.render(React.createElement(AdReports,{session:{today},route:{view:'materials'},
    day:yesterday,localReport:true,localMaterials:true})))
  try{
    await render()
    assert.deepEqual(calls,[today])
    assert.equal(query('.am-header select').value,today)
    assert.match(query('.am-note').textContent,/今天（2026-12-27）尚未取得/)
    assert.equal(query('table'),null)
    assert.match(query('.am-header button').textContent,/查看最近记录 2026-12-26/)
    await act(async()=>query('.am-header button').click())
    assert.equal(query('.am-header select').value,yesterday)
    assert.equal(query('time').textContent,'2026-12-26 10:00')
    assert.doesNotMatch(query('.am-list').textContent,/非全天数据/)
    await act(async()=>query('.am-header button').click())
    assert.equal(query('table'),null)
    latest={...ready,day:today,captured_at:'2026-12-26T20:05:00Z',available_days:[today,yesterday]}
    await render()
    assert.equal(query('time').textContent,'2026-12-27 04:05')
    assert.match(query('.am-list').textContent,/今日快照 · 非全天数据/)
    latest={...latest,captured_at:'invalid'}
    await render()
    assert.equal(query('time'),null)
    assert.match(query('.am-list').textContent,/非全天数据/)
  }finally{
    await act(async()=>root.unmount())
    dom.window.close()
    Object.assign(globalThis,before)
  }
})

test('同日参考占比始终取整份素材快照，明细筛选独立，跨日和金额冲突不出占比',async()=>{
  const day='2026-12-27'
  const ref={accounts:127,first_bps:12,quality_bps:2,total_cents:58564204,standard_cents:0,full_cents:58564204,
    live_cents:46124503,goods_cents:12439701,observed_from:'2026-12-27T15:45:36+08:00',observed_to:'2026-12-27T07:47:16Z'}
  const data={day,state:'ready',scope:'fangzhou_video_library',accounts:2,
    first_rows:2,quality_rows:1,first_cents:70000,quality_cents:12000,overlap_rows:1,overlap_cents:12000,
    captured_at:'2026-12-27T15:46:30+08:00',available_days:[day],
    rows:[{material_id:'1',account_id:'11',first:true,quality:true,cost_cents:12000},
      {material_id:'2',account_id:'22',first:true,quality:false,cost_cents:58000}]}
  const modules={'./liveApi.js':{useRead:()=>({})},'./brandWeeks.js':{beijingToday},'./liveModel.js':{accountsOn:()=>[]},
    './adMaterialRows.js':{materialList,materialMatches,materialDays},
    './ui.jsx':{Button:'button',Tag:'span',money:value=>'¥'+(value/100).toFixed(2)}}
  const AdMaterials=component('AdMaterials.jsx',modules).default
  const dom=new JSDOM('<main></main>',{pretendToBeVisual:true})
  const before={window:globalThis.window,document:globalThis.document,IS_REACT_ACT_ENVIRONMENT:globalThis.IS_REACT_ACT_ENVIRONMENT}
  Object.assign(globalThis,{window:dom.window,document:dom.window.document,IS_REACT_ACT_ENVIRONMENT:true})
  const query=s=>dom.window.document.querySelector(s)
  const root=createRoot(query('main'))
  const render=(patch,today=day)=>act(async()=>root.render(React.createElement(AdMaterials,{
    day,today,metric:'first',fetched:{data:{...data,promotion_reference:{...ref,...patch}}}})))
  try{
    await render()
    const whole=query('.am-reference').textContent
    assert.match(whole,/方舟视频素材库 · 命中 2 户/)
    assert.match(whole,/首发素材0\.12%¥700\.00.*千川优质0\.02%¥120\.00/)
    assert.match(whole,/千川账户 127 户¥585642\.04标准 ¥0\.00 ＋ 全域 ¥585642\.04/)
    assert.match(whole,/2026-12-27 15:45–15:47/)
    assert.match(whole,/不入账.*筛选只影响下方明细/)
    await act(async()=>query('.am-filters input[type=checkbox]').click())
    assert.match(query('.am-filters').textContent,/匹配 1 条 · 库内小计 ¥120\.00/)
    assert.equal(query('.am-reference').textContent,whole)
    const nextDay={observed_from:'2026-12-28T15:45:36+08:00',observed_to:'2026-12-28T15:47:16+08:00'}
    await render(nextDay)
    assert.equal(query('.am-reference'),null)
    await render(nextDay,'2026-12-28')
    assert.match(query('.am-reference').textContent,/2026-12-27 日报 · 导出于 2026-12-28 15:45–15:47/)
    for(const patch of [{observed_from:'2026-12-26T15:45:36+08:00'},{observed_to:'2026-12-27T12:23:34+08:00'},
      {standard_cents:null},{total_cents:0},{full_cents:100},{live_cents:0},{accounts:1},{first_bps:120},{quality_bps:null}]){
      await render(patch)
      assert.equal(query('.am-reference'),null)
      assert.match(query('.am-list').textContent,/库内消耗不计入推广占比/)
      assert.equal(query('tbody').rows.length,1)
    }
  }finally{
    await act(async()=>root.unmount())
    dom.window.close()
    Object.assign(globalThis,before)
  }
})
