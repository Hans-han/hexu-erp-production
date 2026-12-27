import test from 'node:test'
import assert from 'node:assert/strict'
import {JSDOM} from 'jsdom'
import {build} from 'esbuild'
import {createRequire} from 'node:module'
import React,{act} from 'react'
test('报表按原始金额排序、空值置底、分页、列隐藏及重置',async()=>{
 const dom=new JSDOM('<main></main>',{pretendToBeVisual:true})
 const w=dom.window
 Object.assign(globalThis,{window:w,document:w.document,HTMLElement:w.HTMLElement,Node:w.Node,IS_REACT_ACT_ENVIRONMENT:true})
 const {createRoot}=await import('react-dom/client')
 const bundle=await build({entryPoints:['src/ReportGrid.jsx'],bundle:true,write:false,format:'cjs',platform:'node',packages:'external',loader:{'.css':'empty'}})
 const mod={exports:{}}
 new Function('module','require',bundle.outputFiles[0].text)(mod,createRequire(import.meta.url))
 const root=createRoot(document.querySelector('main'))
 const rows=Array.from({length:41},(_,i)=>[String(i),i?i:null])
 const click=sel=>act(async()=>document.querySelector(sel).click())
 const first=()=>document.querySelector('tbody td').textContent
 try{
  await act(async()=>root.render(React.createElement(mod.exports.default,{headers:['品牌','金额'],rows,values:r=>r,mapRow:r=>[r[0],'¥'+r[1]]})))
  assert.equal(document.querySelectorAll('tbody tr').length,20)
  await click('th:nth-child(2) button')
  assert.equal(first(),'40')
  await click('.ls-page button:last-child')
  assert.equal(first(),'20')
  await click('th:nth-child(2) button')
  assert.equal(first(),'1')
  await click('[aria-expanded]')
  await click('.hx-col-picker input')
  assert.equal(document.querySelectorAll('th').length,1)
  await click('.hx-grid-tools button:last-child')
  assert.equal(document.querySelectorAll('th').length,2)
  assert.equal(first(),'0')
 }finally{await act(async()=>root.unmount());w.close()}
})
