// Be compatible with installations that only support the fixed 09:30 run.
export const dailyTimes=Array.from({length:58},(_,i)=>{
  const minutes=570+i*15
  return [Math.floor(minutes/60),minutes%60].map(n=>String(n).padStart(2,'0')).join(':')
})
const keys=['day','week','month']
export function validSchedule(data){
  return data?.enabled===true&&!!data.binding&&Number.isSafeInteger(data.revision)&&data.revision>=0&&
    keys.every(k=>typeof data[k]==='boolean')&&
    (data.excel===undefined||typeof data.excel==='boolean')&&
    (data.excel_available===undefined||typeof data.excel_available==='boolean')&&
    (data.low_balance===undefined||typeof data.low_balance==='boolean')&&
    (data.daily_time===undefined||dailyTimes.includes(data.daily_time))
}
export function sameSchedule(data,expected){
  return validSchedule(data)&&data.binding===expected.binding&&data.revision===expected.revision&&
    (data.excel===true)===(expected.excel===true)&&data.excel_available===expected.excel_available&&
    data.low_balance===expected.low_balance&&keys.every(k=>data[k]===expected[k])&&data.daily_time===expected.daily_time
}
export function saveSchedule(current){
  if(!validSchedule(current))throw Error('订阅状态异常，请重新核对。')
  const {day,week,month,binding,revision,daily_time,low_balance,excel,excel_available}=current
  // A suspended subscription can be cancelled, but cannot be renewed by saving other options.
  const sendExcel=day&&excel===true
  const includeExcel=excel_available===true||(!sendExcel&&excel!==undefined)
  return {day,week,month,binding,revision,confirm:true,...(low_balance===undefined?{}:{low_balance}),
    ...(includeExcel?{excel:sendExcel}:{}),
    ...(daily_time===undefined?{}:{daily_time})}
}
export function setupReason(info,canSubscribe){
  if(!info?.eligible)return '请用本人独立的 ERP 员工账号登录。共享账号不能绑定个人飞书。'
  const setup=info.setup||{}
  if(setup.configured===false)return '请管理员配置飞书应用和授权回调。'
  if(setup.site===false)return '请从正式 ERP 网址进入，当前网址无法完成飞书授权。'
  if(!info.enabled)return info.message||'请管理员检查飞书接入配置。'
  if(setup.bot===false||info.bound&&!info.can_send)return '个人推送尚未启用，请联系管理员检查应用机器人及发送权限。'
  if(setup.ads===false)return '当前岗位没有千川账户的查询权限，请联系管理员核对账户范围。'
  if(setup.reports===false)return '尚未开启千川定时推送，请联系管理员启用报表服务。'
  if(!canSubscribe)return '当前 ERP 账号未开放个人报表订阅，请联系管理员核对岗位权限。'
  return ''
}
