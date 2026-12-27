import test from 'node:test'
import assert from 'node:assert/strict'
import {JSDOM} from 'jsdom'
import {build} from 'esbuild'
import {createRequire} from 'node:module'
import React,{act} from 'react'
import {indexReminders} from '../src/repurchaseIndex.js'

test('复购索引保留顺序、状态和客户区分，输入不修改原始商品',()=>{
 const products=[{}, {due:'2026-12-20'}, {due:'2026-12-19'}, {due:'2026-12-30'},
  {task:{done:true,note:'回访复购需求'}},{task:{done:false}}]
 const rows=indexReminders([{name:'客户甲',products},{name:'客户乙',products:[{sku:'ABC'}]}],'2026-12-20')
 assert.deepEqual(rows['待回访'].map(x=>x.due),['2026-12-19','2026-12-20'])
 assert.deepEqual(['全部','记录不足','已安排','已跟进','即将复购'].map(k=>rows[k].length),[7,2,1,1,1])
 assert.equal(rows['全部'].find(x=>x.searchText.includes('abc')).customer.name,'客户乙')
 assert.equal(products[0].phase,undefined)
})

test('4000 个客户按需渲染，搜索可选末项，取消不改选中值',async()=>{
 const dom=new JSDOM('<main></main>',{pretendToBeVisual:true})
 const w=dom.window
 Object.assign(globalThis,{window:w,document:w.document,HTMLElement:w.HTMLElement,Node:w.Node,IS_REACT_ACT_ENVIRONMENT:true})
 Object.defineProperties(w.HTMLElement.prototype,{scrollHeight:{get(){return 4000*38}},clientHeight:{get(){return 228}},clientWidth:{get(){return 260}}})
 w.HTMLElement.prototype.scrollTo=function({top}){if(this.scrollTop===top)return;this.scrollTop=top;this.dispatchEvent(new w.Event('scroll'))}
 const {createRoot}=await import('react-dom/client')
 const bundle=await build({entryPoints:['src/SmartSelect.jsx'],bundle:true,write:false,format:'cjs',platform:'node',packages:'external',loader:{'.css':'empty'}})
 const mod={exports:{}}
 new Function('module','require',bundle.outputFiles[0].text)(mod,createRequire(import.meta.url))
 const root=createRoot(document.querySelector('main'))
 const options=Array.from({length:4000},(_,i)=>({value:String(i),label:'客户'+i}))
 const changes=[]
 const render=value=>act(async()=>root.render(React.createElement(mod.exports.default,{label:'客户',options,value,onChange:v=>changes.push(v)})))
 try{
  await render('0')
  const field=document.querySelector('input')
  const type=text=>act(async()=>{
   Object.getOwnPropertyDescriptor(w.HTMLInputElement.prototype,'value').set.call(field,text)
   field.dispatchEvent(new w.Event('input',{bubbles:true}))
  })
  const key=key=>act(async()=>{field.dispatchEvent(new w.KeyboardEvent('keydown',{key,bubbles:true,cancelable:true}))})
  await act(async()=>{field.focus();field.click()})
  const count=()=>document.querySelectorAll('[role=option]').length
  assert.ok(count()>0&&count()<20,'mounted '+count())
  await key('End')
  assert.equal(document.querySelector('[data-active=true]')?.textContent,'客户3999')
  await type('3999')
  assert.equal(count(),1)
  await key('ArrowDown')
  await key('Enter')
  assert.deepEqual(changes,['3999'])
  await render('3999')
  assert.equal(field.value,'客户3999')
  await type('无匹配')
  assert.equal(count(),0)
  await key('Escape')
  assert.equal(field.value,'客户3999')
  assert.equal(changes.length,1)
  await act(async()=>field.click())
  await type('客户1234')
  await act(async()=>document.querySelector('[role=option]').click())
  assert.deepEqual(changes,['3999','1234'])
  assert.equal(field.getAttribute('aria-expanded'),'false')
 } finally {await act(async()=>root.unmount());w.close()}
})
