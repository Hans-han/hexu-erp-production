import React from 'react'

const names={day:'日报',excel:'日报 Excel 明细',week:'周报',month:'月报',low_balance:'低余额预警'}
const accepted=new Set(['accepted','waiting','sending'])
export function ReportReceipts({rows=[]}){
  return rows.map(r=><p key={r.kind} className={accepted.has(r.status)?'ea-status':'ea-alert'} role="status">
    <strong>{names[r.kind]} · {r.day}{r.end&&r.end!==r.day?' 至 '+r.end:''}</strong>
    {r.checked_at&&<small>　检查于 {r.checked_at}</small>}<br/>{r.message}
  </p>)
}

export function StaffReportCheck({account}){
  const state=account?.delivery
  if(!state)return null
  const titles=[account.daily&&'日报 '+account.daily_time,state.receipts?.some(r=>r.kind==='excel')&&'Excel 明细',state.weekly&&'周报',state.monthly&&'月报',
    state.receipts?.some(r=>r.kind==='low_balance')&&'低余额预警'].filter(Boolean)
  return <details className="staff-reports">
    <summary>飞书推送检查 · {state.label}</summary>
    <p>{state.reason}</p>
    <small>千川报表权限{state.report_access?'已开放':'未开放'}　·　{titles.join('、')||'无个人订阅'}</small>
    <ReportReceipts rows={state.receipts}/>
    {state.receipts?.length>0&&<small>仅显示当前绑定最近一期。飞书受理后须由本人到机器人私聊确认收件。</small>}
  </details>
}
