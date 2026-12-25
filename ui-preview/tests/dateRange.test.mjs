import {test} from 'node:test'
import assert from 'node:assert/strict'
import {allowedDay,calendar,initialMonths,shiftMonth} from '../src/dateRange.js'
test('months cross year boundaries and allow independent navigation',()=>{
 assert.equal(shiftMonth('2026-12',1),'2027-01')
 assert.equal(shiftMonth('2027-01',-1),'2026-12')
 assert.deepEqual(initialMonths('2026-10-03','2026-12-04','2026-12-24'),['2026-10','2026-12'])
})
test('month grids use Monday start and render leap years correctly',()=>{
 assert.equal(calendar('2024-02').findIndex(Boolean),3)
 assert.equal(calendar('2024-02').at(-1),'2024-02-29')
 assert.equal(calendar('2025-02').at(-1),'2025-02-28')
})
test('same day is valid, reversed dates and dates beyond today are not',()=>{
 assert.equal(allowedDay('2026-12-24','end','2026-12-24','','2026-12-24'),true)
 assert.equal(allowedDay('2026-12-23','end','2026-12-24','','2026-12-24'),false)
 assert.equal(allowedDay('2026-12-25','start','','2026-12-24','2026-12-24'),false)
 assert.equal(allowedDay('2026-12-25','end','2026-12-24','','2026-12-24'),false)
})
