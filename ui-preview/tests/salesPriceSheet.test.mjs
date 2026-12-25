import test from 'node:test'
import assert from 'node:assert/strict'
import {build} from 'esbuild'
import {createRequire} from 'node:module'
import React from 'react'
import {renderToStaticMarkup} from 'react-dom/server'
import {fileURLToPath} from 'node:url'

const compiled=await build({entryPoints:[fileURLToPath(new URL('../src/SalesPriceSheet.jsx',import.meta.url))],
  platform:'node',format:'cjs',bundle:true,write:false,external:['react','react-dom'],loader:{'.css':'empty'}})
const mod={exports:{}}
new Function('module','exports','require',compiled.outputFiles[0].text)(mod,mod.exports,createRequire(import.meta.url))
const {PriceChecks,priceCheckCsv}=mod.exports
const values={client:'下游',brand:'品牌',platform:'平台',order_no:'00010011',sku:'001',sale:2630,supply:1600,qty:3}
const first={pos:2,web_order_no:'00000000123',values,issues:[],variance:true,qty:3,amount:7800,delta:90}
const second={...first,pos:3,saved:{...values,client:'客户甲'},issues:['与已核归属或价格不符，禁止覆盖'],registered:true}
test('价表对比列出原单金额、对下差额、归属与冲突',()=>{
  const body=renderToStaticMarkup(React.createElement(PriceChecks,{items:[first,second]}))
  for (const phrase of ['网店 00000000123','78.00','0.90','客户甲','禁止覆盖','须复核','可新增核价'])assert.ok(body.includes(phrase))
})
test('核价对比 CSV 保留前导零、差额及每行异常，转义公式',()=>{
  const content=priceCheckCsv([first,second,{...first,values:{...values,client:'=ERR'}}])
  assert.match(content,/'00010011/)
  assert.match(content,/'00000000123/)
  assert.match(content,/'=ERR/)
  assert.match(content,/26\.30/)
  assert.match(content,/0\.90/)
  assert.match(content,/禁止覆盖/)
  assert.equal(content.split('\r\n').length,4)
})
