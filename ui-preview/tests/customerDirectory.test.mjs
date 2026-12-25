import test from 'node:test'
import assert from 'node:assert/strict'
import React from 'react'
import {renderToStaticMarkup} from 'react-dom/server'
import {build} from 'esbuild'
import {createRequire} from 'node:module'
import {fileURLToPath} from 'node:url'

const compiled=await build({entryPoints:[fileURLToPath(new URL('../src/SalesBatch.jsx',import.meta.url))],
  platform:'node',format:'cjs',bundle:true,write:false,external:['react','react-dom'],loader:{'.css':'empty'}})
const mod={exports:{}}
new Function('module','exports','require',compiled.outputFiles[0].text)(mod,mod.exports,createRequire(import.meta.url))
const row={line_id:'x',order_no:'01',status:'9090',sku:'001',goods_name:'测试',qty:1,ordered_at:'2026-12-01 12:30:00'}
function render(directory){
  const data={customer_directory:directory,plans:[{client:'客户甲'}],platforms:[],
    snapshot:{state:'ready',clients:['客户甲'],rows:[row],total:1,limit:50,offset:0}}
  return renderToStaticMarkup(React.createElement(mod.exports.default,{data,edit:true,filters:{}}))
}

test('未下单客户仅供核价选用，不虚增订单归属或覆盖已有价目',()=>{
  const html=render({state:'ready',names:['客户甲','新客户乙'],complete:false})
  const list=html.match(/<datalist id="sb-clients">(.*?)<\/datalist>/)[1]
  assert.equal(list.split('客户甲').length,2)
  assert.ok(list.includes('新客户乙'))
  assert.ok(html.includes('list="sb-clients"'))
  assert.ok(html.includes('（部分）'))
  assert.ok(!html.match(/<select aria-label="按客户核价".*?<\/select>/)[0].includes('新客户乙'))
})

test('名录未授权、上游失败或过期时客户仍可手填并保留价目建议',()=>{
  assert.ok(!render().includes('吉客云客户名录'))
  for(const state of ['unavailable','stale']){
    const html=render({state,names:['过期数据']})
    assert.ok(html.includes('可手动填写客户'))
    assert.ok(html.includes('客户甲'))
    assert.ok(!html.includes('过期数据'))
  }
})
