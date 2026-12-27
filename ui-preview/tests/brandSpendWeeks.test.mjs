import test from 'node:test'
import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import { transformSync } from 'esbuild'
import { createRequire } from 'node:module'
import { JSDOM } from 'jsdom'
import React,{act} from 'react'
import * as helpers from '../src/brandWeeks.js'

const today='2026-12-25'
const w=new JSDOM('<main></main>',{pretendToBeVisual:true}).window
for(const name of ['window','document','navigator','HTMLElement','Event'])
 Object.defineProperty(globalThis,name,{value:w[name],configurable:true})
globalThis.IS_REACT_ACT_ENVIRONMENT=true
const {createRoot}=await import('react-dom/client')
const require=createRequire(import.meta.url)
const fixture={state:'ready',days:['2026-12-16','2026-12-21','2026-12-22','2026-12-24'],totals:[12300,5600,null,0],rows:[
 {payer:'甲主体',brand:'甲牌',cents:[12300,5600,null,0]}
],evidence:{'2026-12-22':{source:'account',accounts:2,mapped:0,estimated:1,estimates:{'仅同名牌':100000}}}}

const mod={exports:{}}
const src=readFileSync(new URL('../src/LocalBrandSpend.jsx',import.meta.url),'utf8')
const components={
 './brandWeeks.js':{...helpers,beijingToday:()=>today},
 './liveApi.js':{useRead:path=>{assert.equal(path,'/api/local-brand-spend');return {data:fixture}}},
 './ui.jsx':{money:value=>Number.isFinite(value)?'¥'+(value/100).toFixed(2):'—',
             Button:({children,onClick})=>React.createElement('button',{onClick},children)}
}
new Function('module','exports','require',transformSync(src,{loader:'jsx',format:'cjs'}).code)(
 mod,mod.exports,name=>components[name]??(name.endsWith('.css')?{}:require(name)))

test('Beijing week boundaries and UTC month/year rollover',()=>{
 const now=Date.parse('2027-01-03T16:00:00Z')
 assert.equal(helpers.beijingToday(now),'2027-01-04')
 assert.deepEqual(helpers.brandWeeks(['2026-12-31'],'2027-01-04').map(w=>w[0]),['2027-01-04','2026-12-28'])
 assert.equal(helpers.brandWeeks([],'2027-01-04').length,2)
})

test('brand panel defaults to current week and never puts estimates into official totals',async t=>{
 const root=createRoot(document.querySelector('main'))
 t.after(()=>act(async()=>root.unmount()))
 await act(async()=>root.render(React.createElement(mod.exports.default)))
 const select=document.querySelector('select')
 const metrics=()=>document.querySelector('.lb-verified strong').textContent
 const days=()=>[...document.querySelectorAll('.lb-chart button')]
 const summaries=()=>[...document.querySelectorAll('.lb-group summary')].map(x=>x.textContent)
 assert.equal(select.value,'2026-12-21')
 assert.equal(days().length,7)
 assert.match(days()[3].getAttribute('aria-label'),/已报零元 · ¥0.00/)
 assert.match(days()[4].getAttribute('aria-label'),/未同步/)
 assert.match(days()[5].getAttribute('aria-label'),/未到日期/)
 assert.equal(metrics(),'¥56.00')
 assert.equal(summaries().some(x=>x.includes('仅同名牌')),false)
 const estimates=document.querySelector('.lb-estimates')
 assert.equal(estimates.open,false)
 assert.match(estimates.textContent,/仅同名牌/)
 await act(async()=>days()[1].click())
 assert.equal(metrics(),'暂无已核金额')
 assert.equal(summaries().length,0)
 await act(async()=>{
  select.value='2026-12-14'
  select.dispatchEvent(new Event('change',{bubbles:true}))
 })
 assert.equal(metrics(),'¥123.00')
 assert.equal(days().length,7)
 assert.equal(document.querySelector('.lb-estimates'),null)
})

test('last verified brand day skips no-mapping days and future dates without losing reported zero',()=>{
 assert.equal(helpers.latestVerifiedBrandDay({days:['2026-12-20','2026-12-21','2026-12-24','2026-12-26'],totals:[500,0,null,300]},today),'2026-12-21')
 assert.equal(helpers.latestVerifiedBrandDay({days:['2026-12-24'],totals:[null]},today),'')
})
test('a blank selected week can jump to the most recent verified week',async t=>{
 const root=createRoot(document.querySelector('main'))
 t.after(()=>act(async()=>root.unmount()))
 await act(async()=>root.render(React.createElement(mod.exports.default)))
 // Move evidence one week back from the current week to exercise the actual default recovery path.
 const originalDays=fixture.days.slice()
 const originalState=fixture.totals.slice()
 fixture.days.splice(0,4,'2026-12-16','2026-12-17','2026-12-22','2026-12-24')
 fixture.totals.splice(0,4,12300,0,null,null)
 t.after(()=>{fixture.days.splice(0,4,...originalDays);fixture.totals.splice(0,4,...originalState)})
 await act(async()=>root.render(React.createElement(mod.exports.default,{key:'blank'})))
 assert.match(document.querySelector('.lb-week-gap').textContent,/最近已核品牌日耗：2026-12-17/)
 await act(async()=>[...document.querySelectorAll('.lb-week-gap button')][0].click())
 assert.equal(document.querySelector('select').value,'2026-12-14')
 assert.equal(document.querySelector('.lb-verified strong').textContent,'¥123.00')
})

test('account amounts available independently when same-week brand is unknown',async t=>{
 const day='2026-12-16'
 const before=fixture.totals[0]
 fixture.totals[0]=null
 fixture.rows[0].cents[0]=null
 fixture.account_daily={[day]:{account_cents:9876,unassigned_cents:9876,mapped:0,known:2,accounts:3,unknown:1}}
 const root=createRoot(document.querySelector('main'))
 t.after(()=>{
  fixture.totals[0]=before
  fixture.rows[0].cents[0]=12300
  delete fixture.account_daily
 })
 t.after(()=>act(async()=>root.unmount()))
 let opened=null
 await act(async()=>root.render(React.createElement(mod.exports.default,{openAccounts:date=>{opened=date}})))
 const select=document.querySelector('select')
 await act(async()=>{
  select.value='2026-12-14'
  select.dispatchEvent(new Event('change',{bubbles:true}))
 })
 const section=document.querySelector('[aria-label="千川账户实际日耗"]')
 assert.deepEqual([...section.querySelectorAll('strong')].map(x=>x.textContent),['¥98.76'])
 assert.match(section.textContent,/0 \/ 3 条账户日报/)
 assert.match(section.textContent,/待核占已报消耗.*100.0%/s)
 assert.equal(section.querySelector('.lb-account-action').open,false)
 assert.match(section.querySelector('.lb-account-action').textContent,/本页没有逐户待核清单。.*账户 ID.*投放账户/s)
 await act(async()=>section.querySelector('.lb-account-action button').click())
 assert.equal(opened,day)
 assert.equal(section.textContent.match(/¥98.76/g).length,1)
 assert.match(section.textContent,/1 条缺金额，不按零计/)
 assert.equal(document.querySelector('.lb-verified strong').textContent,'暂无已核金额')
 assert.equal(document.querySelectorAll('.lb-group').length,0)
 await act(async()=>document.querySelector('button[aria-label^="'+day+' ·"]').click())
 assert.match(section.textContent,/2026-12-16/)
})

test('distinguishes missing, double, invalid and available account sources without hiding verified brand detail',async t=>{
 const root=createRoot(document.querySelector('main'))
 t.after(()=>{delete fixture.account_source})
 t.after(()=>act(async()=>root.unmount()))
 for(const [source,expected] of [
  [{state:'not_imported'},/未导入本机千川账户日报/],
  [{state:'duplicate'},/千川账户日报，来源重复/],
  [{state:'invalid'},/账户日报未通过读取或校验/],
  [{state:'out_of_range'},/当前报告范围没有账户记录/],
  [{state:'ready',last:'2026-12-16'},/已同步，但所选周未同步/],
 ]){
  fixture.account_source=source
  await act(async()=>root.render(React.createElement(mod.exports.default,{key:source.state})))
  assert.match(document.querySelector('.local-brand').textContent,expected)
  assert.equal(document.querySelector('.lb-verified strong').textContent,'¥56.00')
 }
})
