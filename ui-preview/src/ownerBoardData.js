// Separate operational ledgers; amounts are integer fen, null means not established.
export const safeAmount = v => Number.isSafeInteger(v) ? v : null
export function sumVerified(values) {
  if (!values.length) return null
  let sum=0
  for (const v of values) {
    if (safeAmount(v)===null || !Number.isSafeInteger(sum+v)) return null
    sum+=v
  }
  return sum
}
export function adsEvidence(overview, info) {
  const known=safeAmount(info?.knownSpend)
  const visible=Number.isSafeInteger(info?.accounts)&&info.accounts>0
  const full=visible&&safeAmount(overview)!==null&&info.missing===0
  return {amount:full?overview:visible?known:null, full, accounts:visible?info.accounts:0,
    received:visible?Math.max(0, info.accounts-(info.missing??info.accounts)):0}
}
export function financeEvidence(groups, key) {
  if (!Array.isArray(groups)) return {amount:null, coverage:0, total:0}
  const verified=groups.map(g=>safeAmount(g[key])).filter(v=>v!==null)
  // Do not silently add a subset of financial sources.
  return {amount:sumVerified(groups.map(g=>safeAmount(g[key]))), coverage:verified.length,total:groups.length}
}

export function financeRowCoverage(groups) {
  return {
    count:sumVerified(groups.map(g=>g.count)),
    known:sumVerified(groups.map(g=>g.known)),
    pending:sumVerified(groups.map(g=>g.pending)),
  }
}

export function grossProfitEvidence(report) {
 const total=report?.total
 const lines=Number.isSafeInteger(total?.lines)&&total.lines>=0?total.lines:0
 const known=Number.isSafeInteger(total?.profit_lines)&&total.profit_lines>0&&total.profit_lines<=lines?total.profit_lines:0
 const amount=known?safeAmount(total.profit_cents):null
 const covered=report?.coverage_window?.state==='covered'&&report?.coverage_window?.archive===true&&!report?.undated?.lines
 return {amount,known,lines,partial:amount!==null&&(!covered||known<lines)}
}
