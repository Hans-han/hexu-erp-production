const pad=n=>String(n).padStart(2,'0')
export const shiftMonth=(month,delta)=>{
 const [y,m]=month.split('-').map(Number), d=new Date(Date.UTC(y,m-1+delta,1))
 return d.getUTCFullYear()+'-'+pad(d.getUTCMonth()+1)
}
export function calendar(month){
 const [y,m]=month.split('-').map(Number)
 const first=new Date(Date.UTC(y,m-1,1)).getUTCDay(), count=new Date(Date.UTC(y,m,0)).getUTCDate()
 return [...Array((first+6)%7).fill(''),...Array.from({length:count},(_,i)=>month+'-'+pad(i+1))]
}
export function allowedDay(day,kind,start,end,max){
 return (!max||day<=max)&&(kind==='start'?(!end||day<=end):(!start||day>=start))
}
export function initialMonths(start,end,today){
 const left=(start||end||today).slice(0,7)
 return [left,end?end.slice(0,7):shiftMonth(left,1)]
}
