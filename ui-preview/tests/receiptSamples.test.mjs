import test from 'node:test'
import {fileURLToPath} from 'node:url'
import assert from 'node:assert/strict'
import {createRequire} from 'node:module'
import {buildSync} from 'esbuild'
import React from 'react'
import {renderToStaticMarkup} from 'react-dom/server'
import {checkReceiptSamples} from '../scripts/receipt-samples.mjs'

// Simulate a cached development filter and a server response that incorrectly
// includes a private movement, even for clients that did not request samples.
function review(acceptance, state='ready'){
  const js=buildSync({
    entryPoints:[fileURLToPath(new URL('../src/ReceiptReview.jsx',import.meta.url))],
    bundle:true,write:false,platform:'node',format:'cjs',
    external:['react','./liveApi.js','./localBook.js','./ui.jsx'],
    define:acceptance===undefined?{}:{__RECEIPT_SAMPLES__:String(acceptance)}
  }).outputFiles[0].text
  const mod={exports:{}}
  const period={start:'2026-12-01',end:'2026-12-25',coverage_end:'2026-12-25 23:59:59',
    pending_receipts:{matched:1},lines:1,observations:{state,matched:1,sample:1,api_checked_at:'2026-12-26 22:00:00',observed_at:'local-only'}}
  const movement={platform:'PRIVATE-MOVEMENT',unit:'箱',taxed:2900,cost:0,status:'未计算'}
  const row={line_id:'local-1',goods_name:'样品',kind:'matched',reason:'请补采购价凭证',qty:1,movement}
  const memory={receiptFilter:{through:period.coverage_end,query:{kind:'observed',q:'',offset:0}}}
  let url,open,order
  const mocks={
    './liveApi.js':{useRead:path=>{url=path;return {data:{...period,state:'ready',total:1,offset:0,rows:[row]}}}},
    './localBook.js':{useLocalBook:()=>({rows:[]})},
    './ui.jsx':{money:n=>String(n),number:n=>String(n),Tag:()=>null,
      Button:({children,onClick})=>{if(children==='核价详情')open=onClick;return null}}
  }
  const realRequire=createRequire(import.meta.url)
  new Function('module','exports','require',js)(mod,mod.exports,name=>mocks[name]||realRequire(name))
  const html=renderToStaticMarkup(React.createElement(mod.exports.default,{memory,period,go:route=>{order=route.work.order}}))
  open()
  return {url,html,review:order.receiptReview}
}

test('正式和默认环境不展示抽查选项，不发送旧筛选或转交样本',()=>{
  for(const enabled of [false,undefined]){
    const {url,html,review:detail}=review(enabled)
    assert.match(url,/kind=all/)
    assert.match(html,/已关联/)
    assert.doesNotMatch(html,/已抽查单价|PRIVATE-MOVEMENT|入库成本单价/)
    assert.deepEqual(detail,{reason:'请补采购价凭证'})
  }
})

test('开发验收可查看抽查，有效期失效撤下选项和核价引用',()=>{
  const valid=review(true)
  assert.match(valid.url,/kind=observed/)
  assert.match(valid.html,/已抽查单价/)
  assert.match(valid.html,/均未成本核算、未结算/)
  assert.match(valid.html,/已用吉客云 API 复核 1 行入库价/)
  assert.match(valid.html,/PRIVATE-MOVEMENT/)
  assert.equal(valid.review.at,'local-only')
  assert.equal(valid.review.movement.taxed,2900)
  const invalid=review(true,'invalid')
  assert.match(invalid.url,/kind=all/)
  assert.doesNotMatch(invalid.html,/已抽查单价|PRIVATE-MOVEMENT/)
  assert.ok(!('movement' in invalid.review))
})

test('构建前限制输出目录，正式产物拦截抽查文案与明细字段',()=>{
  const qa=checkReceiptSamples(true)
  const release=checkReceiptSamples(false)
  assert.throws(()=>qa.configResolved({root:process.cwd(),build:{outDir:'web'}}),/web-acceptance/)
  for(const code of ['按吉客云渠道核实销售平台','platform_resolved','已用吉客云 API 复核','api_checked_at','已抽查单价','data.observations','data.movement.taxed','{movement:row}']){
    assert.throws(()=>release.generateBundle({},[{type:'chunk',code}]),/正式构建混入/)
  }
  assert.doesNotThrow(()=>release.generateBundle({},[{type:'chunk',code:'查看在途报价与送审缺口'}]))
})
