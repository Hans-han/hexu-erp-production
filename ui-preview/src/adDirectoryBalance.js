// Render only verified findings; a missing feed or missing row is not a healthy balance.
export function balanceDirectoryStatus(runways) {
 if (!Array.isArray(runways)) return {low:0,text:'单户余额暂无法核实'}
 if (!runways.length) return {low:0,text:'当前范围无可核账户'}
 const low=runways.filter(r=>r?.alert===true).length
 const pending=runways.filter(r=>typeof r?.alert!=='boolean').length
 return {low,text:low
  ? '余额预警 '+low+' 户'+(pending?' · 待核 '+pending+' 户':'')
  : pending?'单户余额待核 '+pending+' 户':'当前范围无确认低余额'}
}
