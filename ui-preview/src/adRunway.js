import {shift} from './rebateMath.js'

// The monitor observes a balance on the day following the last complete report.
export function comparisonWindow(day, today) {
  const observation = today && day >= today ? today : shift(day, 1)
  return {
    observation, end: shift(observation, -1), previous: shift(observation, -2),
    start: shift(observation, -7), current: observation === today
  }
}

export function spendDifference(value, base) {
  return Number.isSafeInteger(value) && Number.isSafeInteger(base) &&
    Number.isSafeInteger(value-base) ? value-base : null
}

export function completeSum(values) {
  if (!values.length) return null
  let sum = 0
  for (const value of values) {
    if (!Number.isSafeInteger(value) || !Number.isSafeInteger(sum+value)) return null
    sum += value
  }
  return sum
}

export function monitorIndex(report, period) {
  const s = report?.summary
  if (report?.day !== period.observation || s?.kind !== 'monitor' ||
      (period.current && report.today && report.today !== period.observation) ||
      s.start !== period.start || s.end !== period.end || !Array.isArray(report.rows)) return null
  const rows = new Map()
  for (const row of report.rows) {
    const id = row?.account_id
    if (!id || rows.has(id)) return null
    rows.set(id, row)
  }
  return rows
}

const unknown = (status, balance=null) => ({balance, days:null, alert:null, status})

export function accountRunway(row, account, companyId, daily) {
  if (!row) return unknown('缺监控记录')
  if (row.account_id !== account.id || row.company_id !== companyId || account.mismatch)
    return unknown('核对归属')
  const total = daily.length === 7 ? completeSum(daily) : null
  if (total != null && row.total_cents != null && (total !== row.total_cents ||
      daily[6] !== row.yesterday_cents || daily[5] !== row.previous_cents)) return unknown('请刷新日报')
  return monitorRunway(row,total)
}

// For the monitor drawer, the server already supplies the entire seven-day period.
export function monitorRunway(row, total=row.total_cents) {
  if (row.mismatch || row.changed || row.status === '核对归属') return unknown('核对归属')
  // Only the verified, individual balance counts. The reference bid balance may be shared.
  const cash = row.balance_cents
  const verified = Number.isSafeInteger(cash) && cash >= 0 &&
    ['方舟补录','千川账户余额接口'].includes(row.balance_source)
  const balance = verified && row.fresh === true ? cash : null
  if (!Number.isSafeInteger(total) || total < 0 || row.total_cents == null) return unknown('缺日报', balance)
  if (!verified) return unknown('缺单户余额')
  if (row.fresh !== true) return unknown('余额过期')
  if (typeof row.alert !== 'boolean') return unknown('待核实', balance)
  // Compare in fen before rounding. Truncate days so 1.999... never reads as 2.
  const numerator = BigInt(cash)*7n, denominator = BigInt(total)
  if (row.alert !== (numerator < denominator*2n)) return unknown('请刷新日报')
  const days = total > 0 ? numerator*100n/denominator : null
  return {balance, days, alert:row.alert, status:row.status}
}

export function clientRunway(accounts, complete) {
  const low = accounts.filter(item => item.alert === true).length
  const pending = accounts.filter(item => item.alert == null).length
  const days = accounts.reduce((min, item) =>
    item.days != null && (min == null || item.days < min) ? item.days : min, null)
  const balance = complete ? completeSum(accounts.map(item => item.balance)) : null
  return {balance, days, low, pending, incomplete:!complete}
}

export function formatDays(days) {
  if (days == null) return '—'
  if (days === 0n) return '不足 0.01 天'
  return String(days/100n)+'.'+String(days%100n).padStart(2,'0')+' 天'
}
