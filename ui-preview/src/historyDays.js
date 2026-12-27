const day = 86400000
const chinaDay = value => Math.floor((new Date(value).getTime()+8*3600000)/day)
export function dayGroup(created,now=Date.now()){
 const age=chinaDay(now)-chinaDay(created)
 return age<=0?'今天':age===1?'昨天':age<7?'近 7 天':'更早'
}
export const displayTime = new Intl.DateTimeFormat('zh-CN',{timeZone:'Asia/Shanghai',month:'2-digit',day:'2-digit',hour:'2-digit',minute:'2-digit',hour12:false})
