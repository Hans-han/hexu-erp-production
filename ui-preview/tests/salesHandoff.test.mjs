import test from 'node:test'
import assert from 'node:assert/strict'
import {salesHandoff} from '../src/salesHandoff.js'

const row={status:'9090'}
const pending={status:'pending',invoice_need:'special'}
const line={client:'合成客户'}
const get=(item=pending,over={})=>salesHandoff({item,line,row,finance:true,canCollect:true,...over})
test('keeps sales to finance handoff steps and cash separate',()=>{
 const stages=[['none','待销售提交','销售','查看开票资料'],
   ['pending','待财务审核','财务','去审核申请'],
   ['ready','待登记交接','财务','去登记交接'],
   ['handoff','待回录实票','财务','去回录实票'],
   ['issued','实票已回录',null,'查看实票']]
 for(const [status,state,owner,label] of stages){
  const next=get({status,invoice_need:'normal',payment:{can_confirm:true}})
  assert.equal(next.invoice.state,state)
  assert.equal(next.invoice.owner,owner)
  assert.deepEqual(next.invoice.action,{target:'invoice',label})
  assert.equal(next.cash.state,'应收待确认')
 }
 assert.equal(get({status:'none',invoice_need:'none',payment:{can_confirm:true}}).cash.state,'应收待确认')
})
test('handles unpriced, returned, blocked and unsupported phases without guessing',()=>{
 assert.equal(get({status:'unpriced'},{line:null}).cash.state,'待核价')
 assert.equal(get({status:'returned',invoice_request:{reason:'确认抬头'}}).invoice.reason,'确认抬头')
 assert.equal(get({status:'blocked',hold:'待复核'}).invoice.state,'开票需复核')
 assert.equal(get(pending,{line:{hold:'x'}}).invoice.action.target,'price')
 assert.equal(get(pending,{pendingAdjustment:true}).invoice.owner,'另一位财务或管理员')
 assert.equal(get({status:'none',invoice_need:'special',titles:[{has_tax:false}]}).invoice.state,'待补开票资料')
 assert.equal(get({status:'unknown'}).invoice.action,null)
})
test('sales receives only authorized navigation and reads, not finance actions or inferred balances',()=>{
 const options={finance:false,sales:true,line:{receivable_bill:'AR1'},canCollect:true}
 const result=get(pending,options)
 assert.deepEqual(result.invoice.action,{target:'invoice',label:'查看开票进度'})
 assert.equal(result.cash.state,'已登记应收')
 assert.equal(result.cash.action.target,'collect')
 assert.equal(get(pending,{...options,canCollect:false}).cash.action.target,'receivable')
 assert.equal(get({status:'unpriced'},{...options,line:null}).invoice.action.label,'去登记开票需求')
 assert.equal(get({status:'ready'},{financeWrite:false}).invoice.action.label,'查看开票进度')
 assert.equal(get(pending,{...options,line:{hold:'x'}}).invoice.action,null)
})
test('uses actual assigned collector and paid evidence only when finance projection includes it',()=>{
 const opts={line:{receivable:{bill:'AR1'}}}
 assert.equal(get({...pending,payment:{bill:'AR1',balance:120,owner:'经办甲'}},opts).cash.owner,'经办甲')
 assert.equal(get({...pending,payment:{bill:'AR1',balance:0}},opts).cash.state,'本池余额已结清')
 assert.equal(get({...pending,payment:{bill:'AR1',balance:0,issue:'待核实'}},opts).cash.state,'回款待复核')
 assert.equal(get({...pending,payment:{bill:'AR2',balance:0}},opts).cash.state,'已登记应收')
})
