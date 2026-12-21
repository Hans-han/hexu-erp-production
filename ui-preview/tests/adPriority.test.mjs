import test from 'node:test'
import assert from 'node:assert/strict'
import { prioritizeAccounts, prioritizeDirectory } from '../src/adPriority.js'
import { filteredRows } from '../src/adMonitorRows.js'

const account = (id, spend, balance) => Object.freeze({id, spend, balance})
const read = row => ({spend: row.spend, balance: row.balance})
const ids = rows => rows.map(row => row.id)

test('同户同时有消耗和余额优先，组内先看消耗再看余额，保留零消耗账户', () => {
  const input = Object.freeze([
    account('零', 0, 0), account('只有余额', 0, 90000), account('未充值', 60000, 0),
    account('小额', 1, 1), account('高余额', 200, 900), account('高消耗', 201, 1),
    account('低余额', 200, 3), account('未报余额', 70000, null), account('未报消耗', null, 99000)
  ])
  const order = ids(input)
  assert.deepEqual(ids(prioritizeAccounts(input, read)), [
    '高消耗', '高余额', '低余额', '小额', '未报余额', '未充值', '未报消耗', '只有余额', '零'
  ])
  assert.deepEqual(ids(input), order)
})

test('排序相同分数时保持原序，未知与零同级且源记录保持未知', () => {
  const input = [account('z', null, null), account('x', 0, null), account('a', 0, 0),
    account('b', 10, null), account('c', 10, 0), account('y', 1, 2), account('d', 1, 2)]
  assert.deepEqual(ids(prioritizeAccounts(input, read)), ['y', 'd', 'b', 'c', 'z', 'x', 'a'])
  assert.equal(input[0].spend, null)
  assert.equal(input[3].balance, null)
  assert.deepEqual(prioritizeAccounts([], read), [])
  assert.deepEqual(prioritizeDirectory({rows: [], companies: []}, read), {rows: [], companies: []})
})

test('余额预警先筛选全量账户再排序，第三页的活跃账户能进入首页且不漏行', () => {
  const input = Array.from({length: 27}, (_, i) => ({
    id: i, account_id: String(i), name: '投放', customer: i === 25 ? '乙' : '甲',
    alert: i !== 24, yesterday_cents: i < 24 ? 0 : 990 - i, balance_cents: 10
  }))
  const filtered = filteredRows(input, '', '', '甲', 'low')
  const sorted = prioritizeAccounts(filtered, r => ({spend: r.yesterday_cents, balance: r.balance_cents}))
  assert.deepEqual(ids(sorted.slice(0, 12)), [26, ...ids(input.slice(0, 11))])
  assert.deepEqual(ids(sorted.slice(12)), ids(input.slice(11, 24)))
  assert.deepEqual(ids(filtered), [...ids(input.slice(0, 24)), 26])
})

test('客户按最佳匹配账户排序，不能拼接不同户的余额和消耗或计入未命中的高消耗账户', () => {
  const cash = account('现金', 0, 9000), spend = account('消耗', 10000, 0)
  const quiet = account('静止', 0, 0), active = account('活跃', 1, 1)
  const hidden = account('未命中', 99999, 9000), other = account('其他', 2, 1)
  const company = (id, matches, accounts = matches) => Object.freeze({
    id, matches: Object.freeze(matches), accounts: Object.freeze(accounts),
    full: {today: accounts.reduce((sum, a) => sum + a.spend, 0)}
  })
  const input = Object.freeze({
    rows: Object.freeze([cash, spend, quiet, active, other]),
    companies: Object.freeze([company('甲', [cash, spend]), company('乙', [quiet, active], [quiet, hidden, active]),
      company('丙', [other])])
  })
  const result = prioritizeDirectory(input, read)
  assert.deepEqual(ids(result.companies), ['丙', '乙', '甲'])
  assert.deepEqual(ids(result.rows), ['其他', '活跃', '消耗', '现金', '静止'])
  assert.deepEqual(ids(result.companies[1].matches), ['活跃', '静止'])
  assert.deepEqual(ids(result.companies[2].matches), ['消耗', '现金'])
  assert.equal(result.companies[1].full.today, 100000)
  assert.deepEqual(ids(result.companies[1].accounts), ['静止', '未命中', '活跃'])
  assert.deepEqual(ids(input.companies[0].matches), ['现金', '消耗'])
})
