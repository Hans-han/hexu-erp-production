// Optional source test, NODE_PATH with jsdom 26. No service or persistent ledger.
import assert from 'node:assert/strict'
import {createRequire,registerHooks} from 'node:module'
import {readFileSync} from 'node:fs'
import {transformSync} from 'esbuild'
import React,{act,createElement as h} from 'react'
const {JSDOM}=createRequire(import.meta.url)('jsdom')
registerHooks({load(url,ctx,next){
 if(url.endsWith('.css'))return {format:'module',shortCircuit:true,source:''}
 if(url.endsWith('.jsx'))return {format:'module',shortCircuit:true,source:transformSync(readFileSync(new URL(url),'utf8'),{loader:'jsx',format:'esm'}).code}
 return next(url,ctx)
}})
const {window:w}=new JSDOM('<main></main>',{url:'https://example.invalid/',pretendToBeVisual:true})
for(const key of ['window','document','navigator','Event','HTMLElement']){
 Object.defineProperty(globalThis,key,{value:w[key],configurable:true})
}
globalThis.IS_REACT_ACT_ENVIRONMENT=true
const {createRoot}=await import('react-dom/client')
const {default:TaxReviewLines}=await import('../src/TaxReviewLines.jsx')
const root=createRoot(document.querySelector('main'))
const rows=Array.from({length:50},(_,i)=>({
 source:{order_no:'SAMPLE-'+i},sku:'A-'+String(i).padStart(2,'0'),
 invoice:{kind:i%2?'普票':'专票',title:{title:'购方'+i,tax:'TEST'+String(i).padStart(14,'0')},name:'项'+i,amount:100+i,out_qty:i+1,incoming:'不应显示'}
}))
const entries=rows.map((_,i)=>({line_id:String(i),unit:'件',rate:i===2?'6':'13',spec:i+'g',code:i===1||i===2?'':'1111111111111111111'}))
const serials=rows.map((_,i)=>String(i).padStart(20,'0'))
const original=structuredClone({rows,entries,serials})
const display=(n,result)=>act(async()=>root.render(h(TaxReviewLines,{key:n+'-'+result,rows:rows.slice(0,n),entries:entries.slice(0,n),serials:result?serials.slice(0,n):undefined})))
const query=sel=>document.querySelector(sel)
const count=()=>document.querySelectorAll('table[aria-label="税局开票明细"] tbody tr').length
const click=label=>act(async()=>[...document.querySelectorAll('button')].find(el=>el.textContent.startsWith(label)).click())
const search=text=>act(async()=>{
 const input=query('input[type=search]')
 Object.getOwnPropertyDescriptor(w.HTMLInputElement.prototype,'value').set.call(input,text)
 input.dispatchEvent(new Event('input',{bubbles:true}))
})
try{
 await display(1,false)
 assert.equal(query('input'),null)
 assert.equal(count(),1)
 await display(50,false)
 assert.equal(count(),50)
 await click('待补码')
 assert.equal(count(),2)
 assert.match(query('[role=status]').textContent,/2 \/ 50 行 · ¥2\.03.*仍将导出全部 50 行/)
 await search('Ａ-０２ 购方2')
 assert.equal(count(),1)
 for(const s of ['SAMPLE-2','购方2','6%','3 件','2g','¥1.02','待补码'])assert.ok(query('tbody').textContent.includes(s),s)
 await click('普票')
 assert.equal(count(),0)
 assert.match(query('[role=status]').textContent,/未找到匹配明细.*仍将导出全部 50 行/)
 await click('清除筛选')
 assert.equal(count(),50)
 assert.equal(query('input').value,'')
 await search('sample-49')
 assert.equal(count(),1)
 await display(50,true)
 assert.equal(count(),50)
 await search(serials[41])
 assert.equal(count(),1)
 assert.ok(query('tbody').textContent.includes('SAMPLE-41'))
 assert.match(query('[role=status]').textContent,/文件包含全部 50 行/)
 await search(rows[49].invoice.title.tax)
 assert.ok(query('tbody').textContent.includes(serials[49]))
 assert.ok(!query('main').textContent.includes('不应显示'))
 assert.deepEqual({rows,entries,serials},original)
 console.log('通过 · 单行精简、50 行明细、混合票种、缺码与搜索交集、流水号对应、整批范围提示、原始资料不变')
}finally{
 await act(async()=>root.unmount())
 w.close()
}
