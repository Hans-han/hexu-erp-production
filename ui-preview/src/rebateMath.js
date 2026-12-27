// Stateless 2026 calculations. All amounts enter and leave in integer fen.
import {validPeriodLengths} from './viewScope.js'

export const millis = 86400000
export function timestamp(day) {
  if (typeof day !== 'string' || !/^\d{4}-\d{2}-\d{2}$/.test(day)) return NaN
  const ms = Date.parse(day + 'T00:00:00Z')
  return Number.isFinite(ms) && new Date(ms).toISOString().slice(0, 10) === day ? ms : NaN
}

export function shift(isoDay, n) {
  const ms = timestamp(isoDay) + n * millis
  if (!Number.isSafeInteger(n) || !Number.isFinite(ms) || Math.abs(ms) > 8640000000000000) return ''
  return new Date(ms).toISOString().slice(0, 10)
}

function roundFraction(numerator, denominator) {
  return Number((numerator * 2n + denominator) / (denominator * 2n))
}

function awards(total, prior, days, priorDays) {
  const t = BigInt(total), p = BigInt(prior), d = BigInt(days), pd = BigInt(priorDays)
  const diff = t * pd - p * d
  const met=p>0n && diff*20n>=3n*p*d
  const incrementBonus=diff>=0n?roundFraction(diff*3n,pd*200n):null
  const growthBonus=met?roundFraction(t,100n):null
  return {growthBonus,incrementBonus,met,policyPending:!met||incrementBonus==null}
}

function percentage(text) {
  if(text==null || String(text).trim()==='')return null
  const raw=String(text).trim()
  if(!/^(?:\d{1,3}(?:\.\d{0,2})?|\.\d{1,2})$/.test(raw))return null
  const [whole,frac='']=raw.split('.')
  const bps=Number(whole)*100+Number(frac.padEnd(2,'0'))
  return bps<=10000?bps:null
}

// Only the caller's explicitly supplied percentages for this same spend scope.
export function materialAward(total, qualityPct, firstPct) {
  const q=percentage(qualityPct), f=percentage(firstPct)
  if(total==null||!Number.isSafeInteger(total)||total<0||q==null||f==null)return null
  return roundFraction(BigInt(total)*BigInt(q+f),400000n)
}

function fee(total, input) {
  if (input == null || String(input).trim() === '') return null
  const raw = String(input).trim()
  if (!/^(?:\d{1,3}(?:\.\d{0,10})?|\.\d{1,10})$/.test(raw)) return NaN
  const [integer, fraction = ''] = raw.split('.')
  const basis = 10n ** BigInt(fraction.length) * 100n
  const numerator = BigInt(integer + fraction)
  if (numerator > basis) return NaN
  return total == null ? null : roundFraction(BigInt(total) * numerator, basis)
}

export function manualTrial(amount,prior,days,refDays,pct) {
  const cents=raw=>{
    const text=String(raw).trim().replaceAll('，',',')
    if(!/^(?:\d{1,10}|[0-9]{1,3}(?:,\d{3}){1,3})(?:\.\d{1,2})?$/.test(text))return null
    const [integer,fraction='']=text.replaceAll(',','').split('.')
    if(integer.length>10)return null
    return Number(integer)*100+Number(fraction.padEnd(2,'0'))
  }
  return calculatePeriods(cents(amount),cents(prior),days,refDays,pct)
}

export function calculatePeriods(total,refTotal,days,refDays,deductionPct) {
  if(!validPeriodLengths(days,refDays)){
    return {days:0,refDays:0,invalidPeriod:true,missing:true,zeroBase:false,invalidPct:false,
      total:null,refTotal:null,avg:null,refAvg:null,deduction:null,growth:null,
      growthBonus:null,incrementBonus:null,bonus:null,profit:null}
  }
  const avg=total==null?null:Math.round(total/days)
  const refAvg=refTotal==null?null:Math.round(refTotal/refDays)
  const missing = total == null || refTotal == null
  const zeroBase = !missing && refTotal === 0
  const charge = fee(total, deductionPct)
  const invalidPct = Number.isNaN(charge)
  const deduction = invalidPct ? null : charge
  const common = {days, refDays, total, refTotal, avg, refAvg, missing, zeroBase, invalidPct, deduction,
    growth: null, growthBonus: null, incrementBonus: null, bonus: null, profit: null}
  if (missing) return common

  const {growthBonus,incrementBonus,met,policyPending}=awards(total,refTotal,days,refDays)
  const growth=zeroBase?null:100*(total*refDays-refTotal*days)/(refTotal*days)
  const bonus=policyPending?null:growthBonus+incrementBonus
  return {...common,growthBonus,incrementBonus,growth,met,policyPending,bonus,
    // This helper only knows two components; the caller adds verified material before displaying full profit.
    profit:bonus==null||deduction==null?null:bonus-deduction}
}
