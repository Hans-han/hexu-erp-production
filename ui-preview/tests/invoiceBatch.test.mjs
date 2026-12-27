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
const {default:InvoiceBatch,eligible,checkRow,pasteRows,collectBatch}=mod.exports
const titles=[{id:1,title:'甲',client:'甲',tax:'11111111'},{id:2,title:'乙',client:'乙',tax:'22222222'},{id:3,title:'甲分',client:'甲',tax:''}]
const a={source:{order_no:'A',line_id:'a',status:'9090',goods_name:'洗面奶',qty:3},client:'甲',sku:'001',invoice_kind:'专票',net:5000,supply_total:2999,invoice_qty:2}
const b={...a,source:{...a.source,line_id:'b',order_no:'B'},client:'乙',invoice_kind:'普票'}
const d={title_id:'1',in_no:'001234',incoming:'洗面奶',in_amount:'29.99',in_qty:'3',in_diff_reason:'',in_diff_confirmed:false,note:''}
test('only selected ticket kinds, open, unrequested, fulfilled and review-free items',()=>{
 assert.ok(eligible(a))
 for(const patch of [{invoice:{}},{invoice_kind:''},{closed:true},{hold:'待核对'},{pending:1},{has_adjustment:true},{net:0},{invoice_qty:0},{source:{...a.source,status:'4121'}}])
  assert.ok(!eligible({...a,...patch}))
})
test('checks title, tax, supply-cent precision, incoming names and quantity differences',()=>{
 assert.equal(checkRow(a,d,titles).entry.in_amount,2999)
 for(const patch of [{title_id:'2'},{title_id:'3'},{in_qty:'2'},{in_qty:'0'},{in_no:''},{incoming:'面奶'},{in_amount:'50'},{in_amount:'29.999'}])
  assert.equal(checkRow(a,{...d,...patch},titles).entry,null)
 assert.equal(checkRow(a,{...d,in_qty:'2',in_diff_reason:'核对原票',in_diff_confirmed:true},titles).entry.in_qty,2)
})
test('paste fills by exact order and SKU, rejecting conflicts without mutating the draft',()=>{
 const marks={a:d,b:{...d,title_id:'2'}}
 const line=order=>[order,'001','000'+order,'洗面奶','3','29.99'].join('\t')
 const next=pasteRows(line('B')+'\r\n'+line('A'),[a,b],marks)
 assert.equal(next.a.in_no,'000A')
 assert.equal(next.b.in_no,'000B')
 assert.equal(next.b.title_id,'2')
 assert.equal(marks.a.in_no,'001234')
 for(const text of [line('C'),line('A')+'\n'+line('A'),'A\t001'])
  assert.throws(()=>pasteRows(text,[a,b],marks))
 assert.throws(()=>pasteRows(line('A'),[a,{...a}],marks))
})
test('submit is explicit, limited to fifty unique lines and collects only application fields',()=>{
 const marks={a:d,b:{...d,title_id:'2'}}
 const entries=collectBatch([a,b],marks,titles,true).entries
 assert.deepEqual(entries[0],{...d,title_id:1,line_id:'a',in_qty:3,in_amount:2999})
 assert.throws(()=>collectBatch([a,b],marks,titles,false))
 assert.throws(()=>collectBatch([a,a],marks,titles,true))
 assert.throws(()=>collectBatch([],marks,titles,true))
 const rows=Array.from({length:51},(_,i)=>({...a,source:{...a.source,line_id:String(i)}}))
 const many=Object.fromEntries(rows.map((r,i)=>[String(i),d]))
 assert.throws(()=>collectBatch(rows,many,titles,true))
 assert.equal(collectBatch(rows.slice(1),many,titles,true).entries.length,50)
})
test('offline component initially selects nothing and omits already invoiced items',()=>{
 const html=renderToStaticMarkup(React.createElement(InvoiceBatch,{data:{rows:[a,{...b,invoice:{}}],rights:{finance:true},invoice_titles:titles},save:()=>{}}))
 assert.match(html,/本批可选 1 行/)
 assert.match(html,/搜索可申请商品/)
 assert.doesNotMatch(html,/checked=""|提交批量开票申请/)
})
test('批量申请排除无需开票的零售，已登记进项引导到单行复用',()=>{
 const retail={...a,invoice_need:'none',source:{...a.source,order_no:'零售单'}}
 const saved={...b,incoming_invoice:{in_no:'001-B',incoming:'洁面乳'}}
 for(const item of [retail,saved]){
  assert.equal(eligible(item),false)
  assert.equal(checkRow(item,d,titles).entry,null)
  assert.throws(()=>collectBatch([item],{[item.source.line_id]:d},titles,true),/本行已不可申请/)
 }
 const html=renderToStaticMarkup(React.createElement(InvoiceBatch,{
   data:{rows:[a,retail,saved],rights:{finance:true},invoice_titles:titles},save(){},choose(){}}))
 assert.match(html,/本批可选 1 行/)
 assert.doesNotMatch(html,/零售单/)
 assert.match(html,/已登记进项 · 1 行请逐行申请/)
 assert.match(html,/打开商品行/)
 assert.match(html,/001-B/)
 assert.equal((html.match(/type="checkbox"/g)||[]).length,1)
})
test('仅财务待审可沿用进项，拒绝编辑、覆盖粘贴和跳过复核，允许混合批次',()=>{
 const {reviewDraft,reviewEligible}=mod.exports
 const row={...a,status:'pending',
  invoice_request:{title_id:1,title:'甲',kind:a.invoice_kind,status:'pending',qty:2,amount:5000},
  incoming_invoice:{confirmed:true,in_no:'0001',incoming:'商品简称',supplier:'供方',in_qty:2,in_amount:2999,
   receipt_qty:0,receipt_ref:'RK-01',in_diff_reason:'整箱拆分',in_diff_confirmed:true}}
 const draft=reviewDraft(row)
 assert.equal(draft.receipt_qty,'0')
 assert.equal(draft.in_amount,'29.99')
 assert.equal(eligible(row),false)
 assert.equal(reviewEligible(row),true)
 assert.equal(reviewEligible({...row,status:'returned'}),false)
 assert.equal(reviewEligible({...row,invoice_request:null}),false)
 assert.equal(reviewEligible({...row,incoming_invoice:{...row.incoming_invoice,confirmed:false}}),false)
 const marks={a:draft,b:{...d,title_id:'2'}}
 assert.throws(()=>pasteRows('A\t001\t0001\t商品简称\t2\t29.99',[row,b],marks),/请勿覆盖/)
 assert.throws(()=>collectBatch([row,b],marks,titles,false,true))
 assert.throws(()=>collectBatch([row,b],marks,titles,true,false))
 assert.throws(()=>collectBatch([row,b],{...marks,a:{...draft,in_no:'tampered'}},titles,true,true))
 assert.throws(()=>collectBatch([{...row,net:4900},b],marks,titles,true,true))
 const result=collectBatch([row,b],marks,titles,true,true)
 assert.deepEqual(result.entries[0],{line_id:'a',reuse_incoming:true,review_confirmed:true})
 assert.equal(result.entries[1].incoming,'洗面奶')
})
