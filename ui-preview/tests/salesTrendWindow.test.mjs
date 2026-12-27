import test from 'node:test'
import assert from 'node:assert/strict'
import {recentCollectedWindow} from '../src/salesTrendWindow.mjs'
test('uses latest uninterrupted source window rather than bridging collection gaps',()=>{
 assert.deepEqual(recentCollectedWindow(['2026-12-22','2026-11-01','2026-12-23','2026-12-22','2026-12-24',null]),{first:'2026-12-22',last:'2026-12-24'})
 assert.equal(recentCollectedWindow([]),null)
})
test('caps the window and crosses a month if consecutive',()=>{
 assert.deepEqual(recentCollectedWindow(['2026-11-29','2026-11-30','2026-12-01'],2),{first:'2026-11-30',last:'2026-12-01'})
})
