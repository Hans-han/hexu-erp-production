const DAY = 86400000
const asDay = timestamp => new Date(timestamp).toISOString().slice(0,10)
const asTimestamp = day => Date.parse(day+'T00:00:00Z')
export const beijingToday = (now=Date.now()) => asDay(Number(now)+8*3600000)
const monday = timestamp => timestamp-((new Date(timestamp).getUTCDay()+6)%7)*DAY

export function brandWeeks(days, today=beijingToday()) {
  const current=monday(asTimestamp(today))
  const earliest=days.length ? monday(asTimestamp(days[0])) : current-DAY*7
  const last=Math.min(earliest,current-DAY*7)
  const weeks=[]
  for (let t=current; t>=last; t-=DAY*7) {
    weeks.push(Array.from({length:7},(_,i)=>asDay(t+i*DAY)))
  }
  return weeks
}

// An account file can exist for a day without a verified brand mapping.
export function latestVerifiedBrandDay(data,today=beijingToday()) {
  return data.days.reduce((latest,day,i)=>day<=today&&Number.isSafeInteger(data.totals[i])&&day>latest?day:latest,'')
}

export function forBrandWeek(data, week, today=beijingToday()) {
  const indexes=new Map(data.days.map((day,i)=>[day,i]))
  const index=day=> day<=today ? indexes.get(day) : undefined
  return {
    days:week,
    totals:week.map(day=>data.totals[index(day)]??null),
    evidence:week.map(day=>index(day)==null?null:data.evidence?.[day]??{source:'excel'}),
    accountDaily:week.map(day=>index(day)==null?null:data.account_daily?.[day]??null),
    rows:data.rows.map(row=>({...row,cents:week.map(day=>row.cents[index(day)]??null)}))
     .filter(row=>row.cents.some(cents=>cents!=null))
  }
}
