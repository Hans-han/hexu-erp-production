import test from 'node:test'
import assert from 'node:assert/strict'
import {adsEvidence,financeEvidence,financeRowCoverage,sumVerified,grossProfitEvidence} from '../src/ownerBoardData.js'

test('missing data, partial ad spend and a verified 0 are distinct',()=>{
 assert.equal(adsEvidence(0,{accounts:0,missing:0,knownSpend:null}).amount,null)
 assert.deepEqual(adsEvidence(0,{accounts:1,missing:0,knownSpend:0}),{amount:0,full:true,accounts:1,received:1})
 assert.deepEqual(adsEvidence(null,{accounts:3,missing:1,knownSpend:122}),{amount:122,full:false,accounts:3,received:2})
 assert.equal(adsEvidence(null,{accounts:3,missing:3,knownSpend:null}).amount,null)
})
test('financial rollup is unknown when any represented source is unknown',()=>{
 assert.deepEqual(financeEvidence([{received:200},{received:null}],'received'),{amount:null,coverage:1,total:2})
 assert.deepEqual(financeEvidence([{received:0},{received:-10}],'received'),{amount:-10,coverage:2,total:2})
 assert.deepEqual(financeEvidence([],'received'),{amount:null,coverage:0,total:0})
 assert.equal(sumVerified([Number.MAX_SAFE_INTEGER,1]),null)
})

test('record coverage aggregates verified and pending evidence, never defaulting missing counts to 0',()=>{
 assert.deepEqual(financeRowCoverage([{count:4,known:2,pending:2},{count:3,known:3,pending:0}]),{count:7,known:5,pending:2})
 assert.deepEqual(financeRowCoverage([{count:4,known:2,pending:2},{count:3,known:null,pending:0}]),{count:7,known:null,pending:2})
})

test('gross profit only displays money with comparable cost evidence; known zero and incomplete coverage differ',()=>{
 const full={coverage_window:{state:'covered',archive:true},undated:{lines:0}}
 assert.deepEqual(grossProfitEvidence({total:{lines:2,profit_lines:0,profit_cents:0}}),{amount:null,known:0,lines:2,partial:false})
 assert.deepEqual(grossProfitEvidence({...full,total:{lines:2,profit_lines:1,profit_cents:-200}}),{amount:-200,known:1,lines:2,partial:true})
 assert.deepEqual(grossProfitEvidence({...full,total:{lines:1,profit_lines:1,profit_cents:0}}),{amount:0,known:1,lines:1,partial:false})
 assert.equal(grossProfitEvidence({...full,undated:{lines:1},total:{lines:1,profit_lines:1,profit_cents:0}}).partial,true)
})
