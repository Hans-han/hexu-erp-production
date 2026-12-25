import test from 'node:test'
import assert from 'node:assert/strict'
import {amountStatus,ratioStatus,activityGoalIssue} from '../src/localStatsValues.js'
test('statistics distinguish missing, empty, zero denominator and unpriced',()=>{
  assert.equal(amountStatus({lines:2},'net'),'未核价')
  assert.equal(amountStatus({lines:0},'sale'),'无匹配订单')
  assert.equal(amountStatus({lines:2},'sale'),'缺金额')
  assert.equal(amountStatus(null,'cash'),'期间无已登记流水')
  assert.equal(ratioStatus({sale:0,orders:1},{a:'sale',b:'orders'}),'')
  assert.equal(ratioStatus({sale:1,orders:0},{a:'sale',b:'orders'}),'分母为 0')
  assert.equal(ratioStatus({sale:1,orders:1,missing:1},{a:'sale',b:'orders'}),'金额不全')
})

test('activity targets suppress unverified period, missing date, missing amount and partial net',()=>{
 const data={total:{sale:1000,net:600,missing:1,lines:2,priced:1,orders:2},undated:{lines:0}}
 assert.match(activityGoalIssue(data,'net',false),/采集或归档/)
 assert.match(activityGoalIssue({...data,undated:{lines:1}},'orders',true),/缺下单日/)
 assert.match(activityGoalIssue(data,'sale',true),/缺金额/)
 assert.match(activityGoalIssue(data,'net',true),/待核价/)
 assert.equal(activityGoalIssue({...data,total:{...data.total,net:0,priced:2}},'net',true),'')
})
