import {test} from 'node:test'
import assert from 'node:assert/strict'
import {
  accountRunway, clientRunway, comparisonWindow, completeSum, formatDays, monitorIndex, spendDifference
} from '../src/adRunway.js'

const spend=10000000 // ¥100,000/day, in fen
const week=Array(7).fill(spend)
const account={id:'109'}
const row={account_id:'109', company_id:'12', yesterday_cents:spend, previous_cents:spend,
  total_cents:7*spend, fresh:true, balance_source:'千川账户余额接口',
  balance_cents:2*spend, alert:false, status:'余额充足'}
const run=(changes={},daily=week)=>accountRunway({...row,...changes},account,'12',daily)

test('the observation day follows the last complete day, including at year boundaries',()=>{
 const now='2026-01-01'
 const period=comparisonWindow(now,now)
 assert.deepEqual(period,{observation:now,end:'2025-12-31',previous:'2025-12-30',start:'2025-12-25',current:true})
 assert.deepEqual(comparisonWindow('2025-12-31',now),period)
 assert.deepEqual(comparisonWindow('2025-12-20',now),
   {observation:'2025-12-21',end:'2025-12-20',previous:'2025-12-19',start:'2025-12-14',current:false})
})

test('signed difference preserves a zero base and does not fill a missing report with zero',()=>{
 assert.equal(spendDifference(500,0),500)
 assert.equal(spendDifference(0,500),-500)
 assert.equal(spendDifference(0,0),0)
 assert.equal(spendDifference(500,null),null)
 assert.equal(spendDifference(null,0),null)
 assert.equal(completeSum([100,0]),100)
 assert.equal(completeSum([100,null]),null)
 assert.equal(completeSum([1,Number.MAX_SAFE_INTEGER]),null)
})

test('monitor rows must belong to the requested day and a unique account',()=>{
 const p=comparisonWindow('2026-12-05','2026-12-06')
 const report={day:p.observation,summary:{kind:'monitor',start:p.start,end:p.end},rows:[row]}
 assert.equal(monitorIndex(report,p).get('109'),row)
 assert.equal(monitorIndex({...report,day:p.end},p),null)
 assert.equal(monitorIndex({...report,today:'2026-12-07'},p),null)
 assert.equal(monitorIndex({...report,summary:{...report.summary,start:p.previous}},p),null)
 assert.equal(monitorIndex({...report,rows:[row,row]},p),null)
})

test('exact threshold: ¥199,999.99 alerts, ¥200,000.00 does not',()=>{
 const low=run({balance_cents:2*spend-1,alert:true,status:'不足两日'})
 assert.equal(low.alert,true)
 assert.equal(formatDays(low.days),'1.99 天')
 assert.equal(run().alert,false)
 assert.equal(formatDays(run().days),'2.00 天')
 assert.equal(run({balance_cents:0,alert:true}).days,0n)
 assert.equal(run({total_cents:0,yesterday_cents:0,previous_cents:0},Array(7).fill(0)).days,null)
 assert.equal(run({alert:true}).alert,null)
})

test('missing, stale, shared, changed-owner and inconsistent records never report sufficient funds',()=>{
 for(const invalid of [
   {balance_cents:null,latest:{bid_balance_cents:5*spend}},
   {fresh:false},{balance_source:'共享钱包'},{changed:true},{mismatch:true},
   {status:'核对归属'},{company_id:'13'},{account_id:'110'},
   {alert:null},{total_cents:null},{previous_cents:0},{total_cents:7*spend+1}
 ]) assert.equal(run(invalid).alert,null)
 assert.equal(run({fresh:false}).balance,null)
 assert.equal(run({balance_source:'共享钱包'}).balance,null)
 assert.equal(run({balance_source:'方舟补录'}).balance,2*spend)
 assert.equal(run({},[...week.slice(1),null]).alert,null)
 assert.equal(accountRunway(null,account,'12',week).alert,null)
})

test('one rich account cannot conceal another low balance, unknowns remain visible',()=>{
 const rich=run({balance_cents:20*spend})
 const low=run({balance_cents:spend,alert:true})
 const unknown=run({balance_cents:null,alert:null})
 assert.deepEqual(clientRunway([low,rich],true),
   {balance:21*spend,days:100n,low:1,pending:0,incomplete:false})
 assert.deepEqual(clientRunway([low,rich,unknown],true),
   {balance:null,days:100n,low:1,pending:1,incomplete:false})
 assert.equal(clientRunway([rich],false).balance,null)
})
