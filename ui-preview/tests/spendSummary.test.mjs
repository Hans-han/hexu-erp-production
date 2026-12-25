import test from 'node:test'
import assert from 'node:assert/strict'
import {createRequire} from 'node:module'
import {fileURLToPath} from 'node:url'
import {build} from 'esbuild'
import React from 'react'
import {renderToStaticMarkup} from 'react-dom/server'

const code=await build({
  entryPoints:[fileURLToPath(new URL('../src/SpendSummary.jsx',import.meta.url))],
  platform:'node',format:'cjs',bundle:true,write:false,external:['react','react-dom','@tabler/icons-react'],loader:{'.css':'empty'}
})
const mod={exports:{}}
new Function('module','exports','require',code.outputFiles[0].text)(mod,mod.exports,createRequire(import.meta.url))
const render=entries=>renderToStaticMarkup(React.createElement(mod.exports.default,{entries,label:'2026-12-13'}))
const data={total_cents:10000,grant_cents:2200,non_grant_cents:7800,
  standard_cents:2000,standard_grant_cents:350,standard_non_grant_cents:1650,
  promotion_cents:12000,first_cents:6000,quality_cents:6000,overlap_cents:3000,bid_cents:888888}

test('工作台和账户详情用相同的两行消耗明细、两个独立占比',()=>{
  const html=render([data])
  assert.match(html,/推广总消耗.*¥120\.00/)
  assert.match(html,/标准推广.*¥20\.00.*¥3\.50.*¥16\.50.*全域推广.*¥100\.00.*¥22\.00.*¥78\.00/)
  assert.match(html,/首发素材.*¥60\.00.*50\.00%.*优质素材.*¥60\.00.*50\.00%/)
  assert.doesNotMatch(html,/竞价|8,888|待核/)
})
test('只有全域视频时单列实数，缺报、零分母均不展示百分比',()=>{
  const partial=render([{...data,first_cents:null,quality_cents:null,full_first_cents:5550,full_quality_cents:4999}])
  assert.match(partial,/占比待核.*仅全域已核.*¥55\.50.*¥49\.99/)
  assert.doesNotMatch(partial,/%/)
  const zero=render([Object.fromEntries(Object.keys(data).map(k=>[k,0]))])
  assert.match(zero,/无消耗/)
  assert.doesNotMatch(zero,/%|NaN|Infinity/)
})

test('缺报户保留在汇总范围，显示已报户数，禁止把小计标为完整',()=>{
  const html=render([data,{}])
  assert.match(html,/两类推广已报 1 \/ 2 户/)
  assert.match(html,/推广总消耗.*待核/)
  assert.doesNotMatch(html,/50\.00%|¥120\.00/)
})
