import assert from 'node:assert/strict'
import {createRequire} from 'node:module'
import test from 'node:test'
import {fileURLToPath} from 'node:url'
import {build} from 'esbuild'
import {JSDOM} from 'jsdom'
import React, {act} from 'react'

test('报表转办先重查选择，拒绝失效范围，清除原有明细',async()=>{
  const src=fileURLToPath(new URL('../src/',import.meta.url))
  const bundle=await build({
    entryPoints:[src+'AgentBrand.jsx'],bundle:true,write:false,platform:'node',format:'cjs',
    external:['react','react-dom','@tabler/icons-react'],loader:{'.css':'empty'},
    plugins:[{name:'offline-agent-batch',setup(b){
      b.onLoad({filter:/liveApi\.js$/},()=>({contents:
        'export const post=(url,data)=>globalThis.sendTestBatch(url,data);export const api=()=>{throw Error("unexpected GET")}'
      }))
      b.onLoad({filter:/(SalesDesk|InvoiceRequest)\.jsx$/},()=>({contents:'export default function Desk(){throw Error("unexpected desk")}'}))
    }}]
  })
  const dom=new JSDOM('<main></main>',{pretendToBeVisual:true})
  const original={window:globalThis.window,document:globalThis.document,sendTestBatch:globalThis.sendTestBatch,
    IS_REACT_ACT_ENVIRONMENT:globalThis.IS_REACT_ACT_ENVIRONMENT}
  const calls=[]
  const source={line_id:'one',order_no:'ORDER-A',status:'9090',goods_name:'示例商品甲',qty:1}
  let response={brand:'@report',version:5,observed:'2026-12-24',brands:[],
    lines:[{source,item:{status:'unpriced',invoice_need:'pending'}}]}
  Object.assign(globalThis,{window:dom.window,document:dom.window.document,IS_REACT_ACT_ENVIRONMENT:true,
    async sendTestBatch(url,data){
      assert.equal(url,'/api/agent/chat')
      calls.push(data)
      if(data.batch==='handoff')return {count:1}
      assert.deepEqual(data,{batch:'report',ref:'ref',proof:'proof'})
      if(response instanceof Error)throw response
      return response
    }})
  const mod={exports:{}}
  new Function('module','exports','require',bundle.outputFiles[0].text)(mod,mod.exports,createRequire(import.meta.url))
  const {createRoot}=await import('react-dom/client')
  const root=createRoot(document.querySelector('main'))
  const click=label=>act(async()=>{
    const button=[...document.querySelectorAll('button')].find(b=>b.textContent.startsWith(label))
    assert.ok(button&&!button.disabled,label)
    button.click()
  })
  let closed=false
  try{
    await act(async()=>root.render(React.createElement(mod.exports.default,{
      session:{role:'sales'},text:'核对',close:()=>{closed=true},
      sourceReport:{ref:'ref',card:{proof:'proof',rows:[[]],source:'原范围甲'}}
    })))
    await click('选本页')
    await click('转管理员核价')
    assert.deepEqual(calls.map(r=>r.batch),['report','report','handoff','report'])
    assert.deepEqual(calls[2],{batch:'handoff',ids:['one'],version:5,observed:'2026-12-24'})
    await click('选本页')
    response={...response,version:6}
    await click('转管理员核价')
    assert.match(document.body.textContent,/重新勾选/)
    assert.equal(document.querySelector('input[type=checkbox]').checked,false)
    await click('选本页')
    response=Object.assign(Error('原单变化'),{status:409})
    await click('转管理员核价')
    assert.equal(calls.filter(r=>r.batch==='handoff').length,1)
    assert.equal(document.querySelector('article'),null)
    assert.doesNotMatch(document.body.textContent,/示例商品甲|原范围甲|ORDER-A/)
    await click('返回对话重新查询')
    assert.equal(closed,true)
  }finally{
    await act(async()=>root.unmount())
    dom.window.close()
    Object.assign(globalThis,original)
  }
})
