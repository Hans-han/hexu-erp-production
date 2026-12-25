import test from 'node:test'
import assert from 'node:assert/strict'
import {build} from 'esbuild'
import {createRequire} from 'node:module'
import {fileURLToPath} from 'node:url'
import React from 'react'
import {renderToStaticMarkup} from 'react-dom/server'

const result=await build({entryPoints:[fileURLToPath(new URL('../src/InvoiceBatch.jsx',import.meta.url))],
  platform:'node',format:'cjs',bundle:true,write:false,external:['react','react-dom'],loader:{'.css':'empty'}})
const mod={exports:{}}
new Function('module','exports','require',result.outputFiles[0].text)(mod,mod.exports,createRequire(import.meta.url))
const {IncomingGroups,groupFaces,clearFaceChecks,collectBatch,pasteRows}=mod.exports
const titles=[{id:1,title:'示例公司',client:'甲',tax:'11111111'}]
const rows=['a','b'].map(k=>({source:{order_no:k,line_id:k,status:'9090',goods_name:'样品',qty:3},
   client:'甲',name_map:{supplier:'示例供方',incoming:'样品'},sku:'001',invoice_kind:'专票',net:7800,supply_total:4800,invoice_qty:3}))
const common={title_id:'1',incoming:'样品',in_qty:'3',in_diff_reason:'',in_diff_confirmed:false,note:'',
  in_face_reason:'组合结算',in_face_amount:'96.00',in_face_confirmed:true}
const marks={a:{...common,in_no:'in-1',in_amount:'47',receipt_qty:'2',receipt_ref:'收货单01',
  in_diff_reason:'上游多开一件',in_diff_confirmed:true},b:{...common,in_no:'IN-1',in_amount:'49'}}

test('同票整票确认，行金额和实收件数保留，原单与销项数据由服务端派生',()=>{
 const groups=groupFaces(rows,marks)
 assert.equal(groups.size,1)
 assert.ok(groups.get('IN-1').confirmed)
 const html=renderToStaticMarkup(React.createElement(IncomingGroups,{groups,marks,update(){}}))
 assert.match(html,/进项整票核对/)
 assert.match(html,/票面总额/)
 assert.match(html,/行金额差异说明/)
 const entries=collectBatch(rows,marks,titles,true).entries
 assert.deepEqual(entries.map(x=>x.in_amount),[4700,4900])
 assert.ok(entries.every(x=>x.in_face_confirmed&&x.in_face_amount===9600&&!('amount' in x)))
 assert.equal(entries[0].receipt_qty,2)
 assert.equal(entries[0].receipt_ref,'收货单01')
 assert.ok(!('receipt_qty' in entries[1]))
})
test('不可跨票号抵差、漏填证据、超范围、伪造总额或跳过确认',()=>{
 for(const patch of [{in_no:'IN-2'},{in_amount:'48.99'},{in_amount:'47.000'},{receipt_qty:'-1'},
    {receipt_ref:''},{receipt_qty:''},{in_diff_confirmed:false},{in_face_confirmed:false},
    {in_face_reason:''},{in_face_amount:'95.99'},{in_face_amount:'96.001'}]){
   assert.throws(()=>collectBatch(rows,{...marks,a:{...marks.a,...patch}},titles,true))
 }
 assert.throws(()=>collectBatch(rows.slice(0,1),marks,titles,true))
 assert.throws(()=>collectBatch(rows.map(r=>({...r,name_map:{incoming:'样品',supplier:r.source.line_id}})),marks,titles,true))
})
test('变更行或粘贴后清除整票确认，防止沿用上一次勾选',()=>{
 const pasted=pasteRows('b\t001\tIN-1\t样品\t3\t49',rows,marks)
 for(const changed of [pasted,clearFaceChecks(marks)]){
   assert.ok(!changed.a.in_face_confirmed&&!changed.b.in_face_confirmed)
   assert.throws(()=>collectBatch(rows,changed,titles,true))
 }
 assert.equal(marks.a.in_face_confirmed,true)
})

test('缺任一行供方即不能抵差；逐行同额不受影响',()=>{
 const missing=[rows[0],{...rows[1],name_map:undefined}]
 const groups=groupFaces(missing,marks)
 const entry=groups.get('IN-1')
 assert.equal(entry.missingSupplier,true)
 assert.equal(entry.confirmed,false)
 const html=renderToStaticMarkup(React.createElement(IncomingGroups,{groups,marks,update(){}}))
 assert.match(html,/核对每行的供应商/)
 assert.throws(()=>collectBatch(missing,marks,titles,true))
 const matched=Object.fromEntries(Object.entries(marks).map(([key,v])=>
   [key,{...v,in_amount:'48',in_face_amount:'',in_face_reason:'',in_face_confirmed:false}]))
 assert.equal(collectBatch(missing,matched,titles,true).entries.length,2)
})
