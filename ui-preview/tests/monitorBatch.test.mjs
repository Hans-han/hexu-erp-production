import test from 'node:test'
import assert from 'node:assert/strict'
import {parseEvidence} from '../src/monitorBatch.js'
import {deskLabels} from '../src/deskLabels.js'
const id='9007199254740993'
const row={account_id:id,company_id:'a',editable_balance:true,editable_split:true,latest:{},balance_version:1,split_version:0,yesterday_cents:1200}
const report={day:'2026-12-18',summary:{end:'2026-12-17'}}
test('方舟单户长编号保真，批量粘贴拒绝错列、未知、重复和超额',()=>{
 const raw=id+'\t199999.99\t08:10\t证据1'
 const a=parseEvidence(raw,true,report,[row])[0]
 assert.equal(a.account_id,id)
 assert.equal(a.day,report.day)
 assert.equal(a.version,1)
 for (const x of [raw+'\n'+raw,raw+'\t多列',raw.replace(id,'9.007E18'),raw.replace('08:10','25:60'),raw.replace('199999.99','-1')]){
   assert.throws(()=>parseEvidence(x,true,report,[row]))
 }
 assert.throws(()=>parseEvidence(id+',12.01,,ref',false,report,[row]))
 assert.equal(parseEvidence(id+',,0,ref',false,report,[row])[0].day,report.summary.end)
 assert.throws(()=>parseEvidence(id+',1,0,ref',false,report,[{...row,latest:{grant_source:'方舟昨日全域'}}]))
})
test('精简入口遵守共享与财务权限',()=>{
 const session={username:'preview',role:'viewer',desk_writes:[]}
 assert.equal(deskLabels(session).sales,'查销售单与试算')
 session.desk_writes=['/api/sales-desk','/api/collection-desk']
 session.role='finance'
 assert.equal(deskLabels(session).collection,'查看应收池')
 session.username='staff-a'
 assert.equal(deskLabels(session).sales,'销售对账与开票')
 session.role='operations'
 assert.equal(deskLabels(session).collection,'应收认领与跟进')
})
