import test from 'node:test'
import assert from 'node:assert/strict'
import {dayGroup} from '../src/historyDays.js'
test('Shanghai midnight, year end and rolling seven days',()=>{
 const now='2026-12-31T16:00:00Z'
 for(const [time,label] of [['31T16:00','今天'],['31T15:59','昨天'],['25T16:00','近 7 天'],['25T15:59','更早']]){
  assert.equal(dayGroup('2026-12-'+time+':00Z',now),label)
 }
})
