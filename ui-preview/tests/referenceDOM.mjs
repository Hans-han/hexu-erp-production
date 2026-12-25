import assert from 'node:assert/strict'
import {createRequire} from 'node:module'
import {readFileSync} from 'node:fs'
import {setTimeout as wait} from 'node:timers/promises'
import {modules,pages,examples,priority} from '../reference/catalog.mjs'
const {JSDOM}=createRequire(import.meta.url)('jsdom')
const {window:w}=new JSDOM(readFileSync(new URL('../reference/ERP-Map.html',import.meta.url),'utf8'),{runScripts:'dangerously',pretendToBeVisual:true})
const doc=w.document, q=s=>doc.querySelector(s), all=s=>[...doc.querySelectorAll(s)]
const click=async el=>{assert.ok(el);el.click();await wait(15)}
await wait(100)
assert.equal(all('aside button').length,modules.length+3)
for(const [i,name] of modules.entries()){
 await click(all('aside button')[i+3])
 assert.deepEqual(all('.index button').map(x=>x.textContent),pages.filter(r=>r.module===name).map(r=>r.title))
}
const input=q('input')
Object.getOwnPropertyDescriptor(w.HTMLInputElement.prototype,'value').set.call(input,'订单列表')
input.dispatchEvent(new w.Event('input',{bubbles:true}))
await wait(25)
await click(q('.index button'))
assert.equal(q('.detail h2').textContent,'订单列表')
await click(q('.filters button'))
assert.match(q('.filters').textContent,/B2B/)
for(const name of Object.keys(examples)){
 await click(all('.links button').find(b=>b.textContent===name))
 assert.equal(q('.detail h2').textContent,name)
 assert.ok(q('.sample'))
}
await click(all('aside button')[1])
assert.equal(all('.audit article').length,9)
assert.ok(q('.audit').textContent.includes('SIM-AR-015'))
for(const [i,task] of priority.entries()){
 await click(all('aside button')[2])
 await click(all('.task')[i])
 assert.equal(q('.detail h2').textContent,task[2])
}
w.close()
console.log('通过 · 12 模块，225 入口，搜索、更多筛选、重点页面和改进清单跳转')
