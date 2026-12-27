const DAY=86400000
const dayStamp=day=>typeof day==='string'&&/^\d{4}-\d{2}-\d{2}$/.test(day)?Date.parse(day):NaN
const iso=stamp=>new Date(stamp).toISOString().slice(0,10)

// Latest uninterrupted run of collected dates. This describes source coverage,
// not whether an archive or each amount has been verified.
export function recentCollectedWindow(days,limit=30){
 const values=[...new Set((days||[]).map(dayStamp).filter(Number.isFinite))].sort((a,b)=>a-b)
 if(!values.length)return null
 const end=values.at(-1)
 let start=end
 for(let i=values.length-2;i>=0&&start-values[i]===DAY&&end-values[i]<limit*DAY;i--)start=values[i]
 return {first:iso(start),last:iso(end)}
}
