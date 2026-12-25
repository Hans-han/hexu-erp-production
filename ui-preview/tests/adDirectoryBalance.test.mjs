import test from 'node:test'
import assert from 'node:assert/strict'
import {balanceDirectoryStatus} from '../src/adDirectoryBalance.js'
import {accountRunway} from '../src/adRunway.js'

const account={id:'7'}
const low={account_id:'7',company_id:'A',balance_cents:199,balance_source:'千川账户余额接口',
 fresh:true,total_cents:700,yesterday_cents:100,previous_cents:100,alert:true}
const verify=(record,owner='A',days=Array(7).fill(100))=>accountRunway(record,account,owner,days)

test('confirmed own-account runway marks low; exact threshold is not low',()=>{
 const good=verify({...low,balance_cents:200,alert:false})
 assert.deepEqual(balanceDirectoryStatus([verify(low),good]),{low:1,text:'余额预警 1 户'})
 assert.equal(balanceDirectoryStatus([good]).low,0)
})
test('scope mismatch, stale, missing/partial and reference wallet never count as low',()=>{
 const pending=[verify(low,'B'),verify({...low,fresh:false}),verify(null),
  verify({...low,balance_source:'共享钱包'}),verify(low,'A',[null,...Array(6).fill(100)]),{alert:'true'}]
 assert.deepEqual(balanceDirectoryStatus(pending),{low:0,text:'单户余额待核 6 户'})
 assert.deepEqual(balanceDirectoryStatus(null),{low:0,text:'单户余额暂无法核实'})
 assert.equal(balanceDirectoryStatus([]).low,0)
})
test('filtering out the low account leaves only pending, never a company alert',()=>{
 const all=[verify(low),verify(null)]
 assert.deepEqual(balanceDirectoryStatus(all),{low:1,text:'余额预警 1 户 · 待核 1 户'})
 assert.equal(balanceDirectoryStatus(all.slice(1)).low,0)
})
