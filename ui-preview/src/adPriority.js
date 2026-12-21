// Missing amounts have no positive signal for ranking. Never change the displayed values.
const positive = n => Number.isSafeInteger(n) && n > 0 ? n : 0

function accountOrder(read) {
  const ranks = new Map()
  function rank(account) {
    if (!ranks.has(account)) {
      const value = read(account)
      const spend = positive(value.spend)
      const balance = positive(value.balance)
      const tier = (spend ? 2 : 0) + (balance ? 1 : 0)
      ranks.set(account, {tier, spend, balance})
    }
    return ranks.get(account)
  }
  return (a, b) => {
    const x = rank(a), y = rank(b)
    return y.tier - x.tier || y.spend - x.spend || y.balance - x.balance
  }
}

export function prioritizeAccounts(rows, read) {
  return [...rows].sort(accountOrder(read))
}

export function prioritizeDirectory({rows, companies}, read) {
  const compare = accountOrder(read)
  // adDirectory only returns clients with matches. Use one actual account per client,
  // never the spend from one account and the balance from a different one.
  const ordered = companies.map(c => ({...c, matches: [...c.matches].sort(compare)}))
  ordered.sort((a, b) => compare(a.matches[0], b.matches[0]))
  return {rows: [...rows].sort(compare), companies: ordered}
}
