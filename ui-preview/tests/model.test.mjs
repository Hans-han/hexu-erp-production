import test from 'node:test'
import assert from 'node:assert/strict'
import { clients, spend, shift, calc, manualTrial, FIRST_DAY, LAST_DAY } from '../src/model.js'
import {materialAward} from '../src/rebateMath.js'

const all = clients.flatMap(c => c.accounts.map(a => a.id))
const [first, high, negative] = all
const week = (ids, pct) => calc(ids, '2026-12-08', LAST_DAY, '2026-12-01', '2026-12-07', pct)

test('fictional accounts use distinct string IDs and a complete 44-day period', () => {
  assert.equal(clients.length, 8)
  assert.equal(new Set(all).size, 16)
  assert.equal(first, '8800000000003128')
  for (const id of all) {
    for (let n = 0; n < 44; n++) {
      const amount = spend(id, shift(FIRST_DAY, n))
      assert.ok(Number.isSafeInteger(amount) && amount >= 0)
    }
  }
  assert.equal(spend(all[7], LAST_DAY), 0)
  assert.equal(spend(first, '2026-12-15'), null)
  assert.equal(spend('unknown', FIRST_DAY), null)
  assert.equal(shift('2026-12-01', -1), '2026-11-30')
  assert.equal(shift('2026-02-29', 0), '')
})

test('growth below 15% leaves the reward and combined result unconfirmed', () => {
  const r = week(first)
  assert.equal(r.total, 38500000)
  assert.equal(r.refTotal, 35000000)
  assert.equal(spend(first, LAST_DAY), 4929282)
  assert.equal(r.days, 7)
  assert.equal(r.refDays, 7)
  assert.equal(r.avg, 5500000)
  assert.equal(r.refAvg, 5000000)
  assert.equal(r.growth.toFixed(4), '10.0000')
  assert.equal(r.growthBonus, null)
  assert.equal(r.policyPending, true)
  assert.equal(r.incrementBonus, 52500)
  assert.equal(r.bonus, null)
  assert.equal(r.deduction, null)
  assert.equal(r.profit, null)
})

test('growth at cap, negative growth and comparison of unequal periods', () => {
  const r = week(high)
  assert.ok(r.growth > 15)
  assert.equal(r.growthBonus, Math.round(r.total / 100))
  assert.ok(week(negative).growth < 0)
  assert.equal(week(negative).growthBonus, null)
  assert.equal(week(negative).incrementBonus, null)
  assert.equal(week(negative).bonus, null)
  const border=manualTrial('115','100',1,1,'0')
  assert.equal(border.met,true)
  assert.equal(border.growthBonus,115)
  const below=manualTrial('114.99','100',1,1,'0')
  assert.equal(below.growthBonus,null)
  assert.equal(below.bonus,null)
  const v = calc(first, '2026-12-08', '2026-12-12', '2026-12-01', '2026-12-03')
  assert.equal(v.days, 5)
  assert.equal(v.refDays, 3)
  assert.equal(v.incrementBonus, Math.round((v.total / 5 - v.refTotal / 3) * 5 * .015))
})

test('aggregate before applying the growth cap and ignore duplicate IDs', () => {
  const r = week([first, high, first])
  assert.equal(r.total, week(first).total + week(high).total)
  assert.equal(r.policyPending, true)
  assert.equal(r.bonus, null)
  assert.ok(week(high).bonus>0)
  assert.deepEqual(r, week([first, high]))
})

test('deductions distinguish zero, blank, decimal fraction and invalid rates', () => {
  assert.equal(week(high, ' ').profit, null)
  assert.equal(week(high, 0).profit, 299467)
  assert.equal(week(high, '1.5').deduction, 364659)
  assert.equal(week(high, 1.5).profit, -65192)
  assert.equal(week(first, '.1').deduction, 38500)
  assert.equal(week(first, '100.00').deduction, 38500000)
  for (const pct of ['1e4', -1, '500', '100.01', Infinity, 'bad']) {
    const r = week(high, pct)
    assert.equal(r.invalidPct, true)
    assert.equal(r.deduction, null)
    assert.equal(r.profit, null)
    assert.equal(r.bonus, 299467)
  }
})

test('a zero prior leaves growth pending without invented scenarios', () => {
  const r = week(all.at(-1), 1)
  assert.equal(r.refTotal, 0)
  assert.equal(r.missing, false)
  assert.equal(r.zeroBase, true)
  assert.equal(r.growth, null)
  assert.equal(r.bonus, null)
  assert.equal(r.growthBonus, null)
  assert.equal(r.profit, null)
  assert.equal(r.incrementBonus,24178)
  assert.equal(r.policyPending,true)
  assert.equal(r.scenarios,undefined)
})

test('invalid ranges and missing accounts never masquerade as zero spend', () => {
  for (const r of [
    week([]), week(['missing', first]), week(null),
    calc(first, FIRST_DAY, LAST_DAY, '2026-10-31', FIRST_DAY),
    calc(first, LAST_DAY, FIRST_DAY, FIRST_DAY, FIRST_DAY),
    calc(first, '2026-11-31', LAST_DAY, FIRST_DAY, FIRST_DAY),
  ]) {
    assert.equal(r.missing, true)
    assert.equal(r.zeroBase, false)
    assert.equal(r.bonus, null)
    assert.equal(r.profit, null)
    assert.equal(r.scenarios, undefined)
  }
})

test('manual trial validates numbers and shares automatic arithmetic',()=>{
 const m=manualTrial('420,000.00','350000.00',7,7,'0.5')
 assert.equal(m.bonus,525000)
 assert.equal(m.profit,315000)
 assert.equal(manualTrial('100','0',7,7,'').scenarios,undefined)
 assert.equal(manualTrial('1,00','100',7,7,'').missing,true)
 assert.equal(manualTrial('10.009','100',7,7,'').missing,true)
 assert.equal(manualTrial('','100',7,7,'').missing,true)
})

test('素材两项必须都已核实，各占 10% 时合计计奖率为 0.50%',()=>{
 assert.equal(materialAward(84000,'10','10'),420)
 assert.equal(materialAward(84000,'10',''),null)
 assert.equal(materialAward(84000,'0',''),null)
 assert.equal(materialAward(84000,'0','0'),0)
 assert.equal(materialAward(84000,'100.01','0'),null)
 assert.equal(materialAward(null,'10','10'),null)
})
