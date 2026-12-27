import test from 'node:test'
import assert from 'node:assert/strict'
import React,{act} from 'react'
import {JSDOM} from 'jsdom'
import {useRead,bindSession} from '../src/liveApi.js'

test('相同的并发只读请求合并，切换账号不复用，最后一位读者离开才取消',async t=>{
 const dom=new JSDOM('<main></main>',{url:'http://localhost/'})
 const prior=new Map()
 for(const [k,v] of Object.entries({window:dom.window,document:dom.window.document,IS_REACT_ACT_ENVIRONMENT:true})){
  prior.set(k,globalThis[k]);globalThis[k]=v
 }
 const {createRoot}=await import('react-dom/client')
 const calls=[]
 t.mock.method(globalThis,'fetch',async (path,{signal})=>new Promise((resolve,reject)=>{
  signal.addEventListener('abort',()=>reject(new Error('aborted')),{once:true})
  calls.push({signal,resolve:()=>resolve(Response.json({rows:[1]}))})
 }))
 const root=createRoot(document.querySelector('main'))
 t.after(async()=>{await act(()=>root.unmount());bindSession(null);dom.window.close();for(const [k,v] of prior)globalThis[k]=v})
 function Reader(){return useRead('/api/sales-desk?view=source').data?.rows[0]??null}
 const show=(...keys)=>act(()=>root.render(keys.map(key=>React.createElement(Reader,{key}))))
 bindSession('first')
 await show('a','b')
 assert.equal(calls.length,1)
 await show('b')
 assert.equal(calls[0].signal.aborted,false)
 bindSession('second')
 await show('c','d')
 assert.equal(calls[0].signal.aborted,true)
 assert.equal(calls.length,2)
 await act(async()=>calls[1].resolve())
 assert.equal(document.querySelector('main').textContent,'11')
 await show('e')
 assert.equal(calls.length,3)
 await show()
 assert.equal(calls[2].signal.aborted,true)
})
