import test from 'node:test'
import assert from 'node:assert/strict'
import {build} from 'esbuild'
import {createRequire} from 'node:module'
import React from 'react'
import {renderToStaticMarkup} from 'react-dom/server'
import {fileURLToPath} from 'node:url'

test('银行核对分列销售、销项、银行净收，提供差异筛选与流水导出',async()=>{
 const result=await build({entryPoints:[fileURLToPath(new URL('../src/BankReconcile.jsx',import.meta.url))],
   platform:'node',format:'cjs',bundle:true,write:false,external:['react','react-dom'],loader:{'.css':'empty'}})
 const mod={exports:{}}
 new Function('module','exports','require',result.outputFiles[0].text)(mod,mod.exports,createRequire(import.meta.url))
 const render=(el,props)=>renderToStaticMarkup(React.createElement(el,props))
 const {BankResult,default:Bank,bankColumns}=mod.exports
 const range={start:'2026-11-30',end:'2026-11-30'}
 const markup=render(Bank,{range,data:{matched:1}})
 assert.equal(bankColumns.length,8)
 assert.match(markup,/下载流水模板/)
 assert.match(markup,/核对银行流水/)
 const view=render(BankResult,{range,result:{total:1234,bank:[{},{}],excluded:1,balanced:0,
   lines:[{order:'000023',line_id:'SIM-1',sku:'X1',client:'C',issued:7800,sale:7800,bank:1234,delta:-6566,status:'部分到账'}]}})
 for (const label of ['只看待核对','订单与发票','逐笔流水','000023','销售净额','销项净额','银行净收','部分到账','导出本表 CSV','排除 1 条','12.34'])assert.ok(view.includes(label),label)
})
