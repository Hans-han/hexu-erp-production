import test from 'node:test'
import assert from 'node:assert/strict'
import {readFileSync} from 'node:fs'
import {createRequire} from 'node:module'
import {transformSync} from 'esbuild'
import {JSDOM} from 'jsdom'
import React,{act} from 'react'
import * as dates from '../src/dateRange.js'
const w=new JSDOM('<main></main>',{pretendToBeVisual:true}).window
for(const k of ['window','document','navigator','HTMLElement','Event']){
 Object.defineProperty(globalThis,k,{value:w[k],configurable:true})
}
globalThis.requestAnimationFrame=w.requestAnimationFrame.bind(w)
globalThis.IS_REACT_ACT_ENVIRONMENT=true
const {createRoot}=await import('react-dom/client')
const require=createRequire(import.meta.url), mod={exports:{}}
const src=readFileSync(new URL('../src/DateRange.jsx',import.meta.url),'utf8')
new Function('module','exports','require',transformSync(src,{loader:'jsx',format:'cjs'}).code)(
 mod,mod.exports,name=>name==='./dateRange.js'?dates:name.endsWith('.css')?{}:require(name))
test('select both months, apply once, and cancel without publishing',async t=>{
 const root=createRoot(document.querySelector('main')), changes=[]
 t.after(()=>act(async()=>root.unmount()))
 await act(async()=>root.render(React.createElement(mod.exports.default,{
  label:'下单日期',start:'2026-11-25',end:'2026-12-24',onApply:(...v)=>changes.push(v)
 })))
 const click=async label=>act(async()=>{
  const b=[...document.querySelectorAll('button')].find(x=>x.getAttribute('aria-label')===label||x.textContent===label)
  assert.ok(b,label);assert.equal(b.disabled,false,label);b.click()
 })
 await click('下单日期2026-11-25 至 2026-12-24')
 await click('开始日期 2026-11-28')
 await click('结束日期 2026-12-01')
 assert.deepEqual(changes,[])
 await click('应用')
 assert.deepEqual(changes,[['2026-11-28','2026-12-01']])
 assert.equal(document.querySelector('[role=dialog]'),null)
 await click('下单日期2026-11-25 至 2026-12-24')
 await click('取消')
 assert.equal(changes.length,1)
})
