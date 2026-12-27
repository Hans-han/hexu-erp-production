// Read-only fixture to verify strict vs. explicitly reviewed historical comparisons.
import assert from 'node:assert/strict'
import {registerHooks} from 'node:module'
import {readFileSync} from 'node:fs'
import {transformSync} from 'esbuild'
import {act,createElement as h} from 'react'
import {JSDOM} from 'jsdom'

registerHooks({load(url,ctx,next){
 if(url.endsWith('.css'))return {format:'module',shortCircuit:true,source:''}
 if(url.endsWith('/DistributionCustomers.jsx'))return {format:'module',shortCircuit:true,source:'export default function Wrapper({children}){return children}'}
 if(!url.endsWith('.jsx'))return next(url,ctx)
 return {format:'module',shortCircuit:true,source:transformSync(readFileSync(new URL(url),'utf8'),{loader:'jsx',format:'esm'}).code}
}})
const dom=new JSDOM('<main></main>',{url:'https://example.invalid/',pretendToBeVisual:true})
for(const name of ['window','document','navigator','CustomEvent','Event','HTMLElement']){
 Object.defineProperty(globalThis,name,{value:dom.window[name],configurable:true})
}
globalThis.IS_REACT_ACT_ENVIRONMENT=true
const {createRoot}=await import('react-dom/client')
const {bindSession}=await import('../src/liveApi.js')
const {default:Page}=await import('../src/DistributionPage.jsx')
const shop={account:'示例店',channel:'分销',cutoff:'2026-12-01',lines:6,orders:6,seed:2,later:4,later_orders:4,
 linked:4,consistent:3,priced:3,matched_orders:3,blocked:0,different:0,missing:1}
const daily={...shop,extra_confirmed:2,extra_safe:1,measurement_groups:1,measurement_lines:2,
 strict_consistent:1,strict_matched_orders:1,repeat_groups:1,repeat_hits:1}
const result=t=>({stores:[t],totals:t})
let fixture={day:result(shop),rolling:result(daily)}
const requests=[]
globalThis.fetch=async(path,opts)=>{
 requests.push([path,opts.method||'GET'])
 return new Response(JSON.stringify(fixture),{status:200,headers:{'Content-Type':'application/json'}})
}
const root=createRoot(document.querySelector('main'))
const render=async key=>{
 bindSession(key)
 await act(async()=>root.render(h(Page,{key})))
}
const q=s=>document.querySelector(s)
const click=async el=>act(async()=>el.click())
try{
 await render('a')
 assert.equal(q('[aria-pressed="true"]').textContent,'每日补核')
 assert.equal(q('.dr-results div:last-child strong').textContent,'25.00%')
 assert.equal(q('tbody td:last-child').textContent,'25.00%')
 assert.match(q('details').textContent,/2 行计量待核/)
 assert.match(q('.dr-rolling').textContent,/未计入上表.*多覆盖 1 行.*50.00%/)
 await click(q('input[type=checkbox]'))
 assert.equal(q('.dr-results div:last-child strong').textContent,'75.00%')
 assert.equal(q('tbody td:last-child').textContent,'75.00%')
 assert.doesNotMatch(q('details').textContent,/行计量待核/)
 await click(q('.dr-tabs button:first-child'))
 assert.equal(q('.dr-rolling'),null)
 await click(q('.dr-tabs button:last-child'))
 assert.equal(q('input[type=checkbox]').checked,false)
 assert.deepEqual(requests,[['/api/local-distribution?replay=1','GET']])
 fixture={day:result({...shop,later:0,consistent:0,priced:0,matched_orders:0,linked:0,later_orders:0,missing:0})}
 await render('b')
 assert.equal(q('[aria-pressed="true"]').textContent,'首日建档')
 assert.doesNotMatch(q('main').textContent,/NaN|Infinity/)
 fixture={rolling:{stores:[],totals:{}}}
 await render('c')
 assert.equal(q('main').textContent,'')
 console.log('distribution trial modes · strict default, opt-in, reset and empty scope passed')
}finally{
 await act(async()=>root.unmount())
 dom.window.close()
}
