import test from 'node:test'
import assert from 'node:assert/strict'
import { adDirectory, directoryPrioritySpend, prioritySpend } from '../src/adDirectory.js'
import { prioritizeDirectory } from '../src/adPriority.js'
import { clients, spend, shift } from '../src/model.js'
import { idsOf, cost, growth, mtd } from '../src/reporting.js'

const DAY = '2026-12-14'

test('标准推广单独活跃也能通过当日筛选，昨日有消耗不能代替今天，客户合计仍是全域', () => {
  const client = clients.find(c => c.name === '南风茶事')
  const account = client.accounts.find(a => spend(a.id, DAY) === 0)
  const row = {
    company_id: client.id,
    latest: { total_cents: 0, standard_cents: 200, promotion_cents: 200 },
    today: { company_id: client.id, total_cents: 0, standard_cents: 0, promotion_cents: 0 }
  }
  const index = new Map([[account.id, row]])
  const filter = today => adDirectory(DAY, account.id, true, [client], index, today)
  assert.equal(filter(true).rows.length, 0)
  assert.equal(filter(false).rows.length, 1)
  row.today = { company_id: client.id, total_cents: 0, standard_cents: 500, promotion_cents: 500 }
  const current = filter(true)
  assert.equal(current.rows[0].id, account.id)
  assert.equal(current.companies[0].matched.today, 0)
  assert.equal(current.companies[0].full.today, cost(idsOf(client), DAY))
  delete row.today
  assert.equal(filter(true).rows.length, 0)
})

test('只合并归属及金额一致的推广数据，已核对的单一渠道可用作活跃信号', () => {
  const account = { id: 'a' }
  const row = { company_id: 'old', latest: { total_cents: 0, standard_cents: 100 },
    today: { company_id: 'new', total_cents: 0, standard_cents: 200 } }
  const index = new Map([[account.id, row]])
  assert.equal(directoryPrioritySpend(account, 'new', 0, index, true), 200)
  assert.equal(directoryPrioritySpend(account, 'new', 0, index), null)
  assert.equal(directoryPrioritySpend(account, 'old', 0, index, true), null)
  assert.equal(directoryPrioritySpend({...account, mismatch: true}, 'old', 0, index), null)
  assert.equal(prioritySpend(0, {...row.latest, owner_mismatch: true}), null)
  assert.equal(prioritySpend(0, {...row.latest, standard_split_issue: 'daily_mismatch'}), 0)
  assert.equal(prioritySpend(0, {...row.latest, total_cents: 12}), 0)
  assert.equal(prioritySpend(0, {...row.latest, promotion_cents: 111}), 0)
  assert.equal(prioritySpend(10, { standard_cents: null, bid_cents: 20000 }), 10)
  assert.equal(prioritySpend(null, { total_cents: null, standard_cents: 17 }), 17)
  assert.equal(prioritySpend(null, { bid_cents: 12 }), null)
  assert.equal(prioritySpend(2, { standard_cents: Number.MAX_SAFE_INTEGER }), 2)
})

test('优先按钮用末个完整日的两类推广合计排序，忽略当天实时金额', () => {
  const rows = ['zero', 'full', 'both', 'standard'].map(id => ({id, client: {id: 'c'}}))
  const entries = [[0, 0], [100, 0], [70, 40], [0, 130]]
  const index = new Map(rows.map(({id}, i) => {
    const [full, standard] = entries[i]
    return [id, {
      company_id: 'c', today: { company_id: 'c', total_cents: 0, standard_cents: i ? 0 : 900 },
      latest: { total_cents: full, standard_cents: standard, promotion_cents: full + standard }
    }]
  }))
  const ranked = prioritizeDirectory({rows, companies: [{matches: rows}]}, a => ({
    balance: 1, spend: directoryPrioritySpend(a, a.client.id, index.get(a.id).latest.total_cents, index)
  }))
  assert.deepEqual(ranked.rows.map(a => a.id), ['standard', 'both', 'full', 'zero'])
  assert.deepEqual(ranked.companies[0].matches, ranked.rows)
})

test('activeOnly on 2026-12-14 keeps full client totals while matched tracks active account for 南风茶事', () => {
  const nanfeng = clients.find(c => c.name === '南风茶事')
  assert.ok(nanfeng, '南风茶事 should exist in clients')
  assert.equal(nanfeng.accounts.length, 2)

  const activeAccount = nanfeng.accounts.find(a => spend(a.id, DAY) > 0)
  const inactiveAccount = nanfeng.accounts.find(a => spend(a.id, DAY) === 0)
  assert.ok(activeAccount, '南风茶事 should have 1 active account on 2026-12-14')
  assert.ok(inactiveAccount, '南风茶事 should have 1 zero-spend account on 2026-12-14')

  const { rows, companies } = adDirectory(DAY, '', true)
  assert.ok(rows.every(r => spend(r.id, DAY) > 0))
  assert.ok(rows.some(r => r.id === activeAccount.id))
  assert.ok(!rows.some(r => r.id === inactiveAccount.id))

  const entry = companies.find(c => c.id === nanfeng.id)
  assert.ok(entry)
  assert.equal(entry.accounts.length, 2)
  assert.equal(entry.matches.length, 1)
  assert.equal(entry.matches[0].id, activeAccount.id)
  assert.equal(entry.matches[0].client.id, nanfeng.id)

  const prevDay = shift(DAY, -1)
  const allIds = idsOf(nanfeng)
  const activeIds = [activeAccount.id]

  assert.equal(entry.full.month, 35914337)
  assert.equal(entry.matched.month, 25345418)
  assert.equal(entry.full.today, cost(allIds, DAY))
  assert.equal(entry.matched.today, cost(activeIds, DAY))
  assert.equal(entry.full.change, growth(entry.full.today, cost(allIds, prevDay)))
  assert.equal(entry.matched.change, growth(entry.matched.today, cost(activeIds, prevDay)))
})

test('single keyword search matches case- and whitespace-insensitively without shrinking full totals', () => {
  const nanfeng = clients.find(c => c.name === '南风茶事')
  const activeAccount = nanfeng.accounts.find(a => spend(a.id, DAY) > 0)
  const inactiveAccount = nanfeng.accounts.find(a => spend(a.id, DAY) === 0)

  const byAccountId = adDirectory(DAY, `  ${activeAccount.id.toUpperCase()}  `, false)
  assert.equal(byAccountId.rows.length, 1)
  assert.equal(byAccountId.companies.length, 1)
  assert.equal(byAccountId.companies[0].id, nanfeng.id)
  assert.equal(byAccountId.companies[0].matches.length, 1)
  assert.equal(byAccountId.companies[0].matches[0].id, activeAccount.id)
  assert.equal(byAccountId.companies[0].full.month, 35914337)
  assert.equal(byAccountId.companies[0].matched.month, 25345418)

  const byClientName = adDirectory(DAY, ' 南风 茶事 ', false)
  assert.equal(byClientName.companies.length, 1)
  assert.equal(byClientName.companies[0].matches.length, 2)
  assert.deepEqual(byClientName.companies[0].matched, byClientName.companies[0].full)
  assert.equal(byClientName.companies[0].full.month, 35914337)

  const inactiveWithActiveOnly = adDirectory(DAY, inactiveAccount.id, true)
  assert.deepEqual(inactiveWithActiveOnly, { rows: [], companies: [] })
})

test('unmatched query returns empty rows and companies', () => {
  const res = adDirectory(DAY, '完全不存在的关键词_NO_MATCH_999', false)
  assert.deepEqual(res, { rows: [], companies: [] })

  const activeRes = adDirectory(DAY, '完全不存在的关键词_NO_MATCH_999', true)
  assert.deepEqual(activeRes, { rows: [], companies: [] })
})

test('three-account client with 2 of 3 matched computes full vs matched accurately', () => {
  const realAccounts = clients.flatMap(c => c.accounts)
  assert.ok(realAccounts.length >= 3)
  const [a0, a1, a2] = realAccounts

  const customSource = [
    {
      id: 'c-three',
      name: '三户测试客户',
      accounts: [
        { id: a0.id, name: '星火搜索主户' },
        { id: a1.id, name: '星火信息流户' },
        { id: a2.id, name: '常规备用账户' },
      ],
    },
  ]

  const { rows, companies } = adDirectory(DAY, '星火', false, customSource)
  assert.equal(rows.length, 2)
  assert.equal(companies.length, 1)

  const c = companies[0]
  assert.equal(c.accounts.length, 3)
  assert.deepEqual(c.matches.map(a => a.id), [a0.id, a1.id])
  assert.ok(c.matches.every(a => a.client === customSource[0]))

  const prevDay = shift(DAY, -1)
  const allIds = [a0.id, a1.id, a2.id]
  const matchedIds = [a0.id, a1.id]

  assert.equal(c.full.today, cost(allIds, DAY))
  assert.equal(c.full.change, growth(c.full.today, cost(allIds, prevDay)))
  assert.equal(c.full.month, mtd(allIds, DAY))

  assert.equal(c.matched.today, cost(matchedIds, DAY))
  assert.equal(c.matched.change, growth(c.matched.today, cost(matchedIds, prevDay)))
  assert.equal(c.matched.month, mtd(matchedIds, DAY))
})

test('sorts companies by full.today descending, preserves nulls last, and does not mutate source', () => {
  const nanfeng = clients.find(c => c.name === '南风茶事')
  const activeAccount = nanfeng.accounts.find(a => spend(a.id, DAY) > 0)
  const inactiveAccount = nanfeng.accounts.find(a => spend(a.id, DAY) === 0)

  const source = Object.freeze([
    Object.freeze({
      id: 'c-null',
      name: '缺数客户',
      accounts: Object.freeze([Object.freeze({ id: 'missing-account-id', name: '缺失账户' })]),
    }),
    Object.freeze({
      id: 'c-zero',
      name: '零耗客户',
      accounts: Object.freeze([Object.freeze({ id: inactiveAccount.id, name: '零耗账户' })]),
    }),
    Object.freeze({
      id: 'c-high',
      name: '高耗客户',
      accounts: Object.freeze([Object.freeze({ id: activeAccount.id, name: '活跃账户' })]),
    }),
  ])

  const before = JSON.stringify(source)
  const { companies, rows } = adDirectory(DAY, '', false, source)

  assert.equal(JSON.stringify(source), before)
  assert.equal(rows.length, 3)
  assert.deepEqual(companies.map(c => c.id), ['c-high', 'c-zero', 'c-null'])
  assert.ok(companies[0].full.today > 0)
  assert.equal(companies[1].full.today, 0)
  assert.deepEqual(companies[2].full, { today: null, change: null, month: null })
  assert.deepEqual(companies[2].matched, { today: null, change: null, month: null })
  assert.equal('matches' in source[0], false)
  assert.equal('client' in source[0].accounts[0], false)
})
