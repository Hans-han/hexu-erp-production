import {test} from 'node:test'
import assert from 'node:assert/strict'
import {build} from 'esbuild'
import {createRequire} from 'node:module'
import {fileURLToPath} from 'node:url'
import React from 'react'
import {renderToStaticMarkup} from 'react-dom/server'

const result=await build({entryPoints:[fileURLToPath(new URL('../src/FeishuReports.jsx',import.meta.url))],
  platform:'node',format:'cjs',bundle:true,write:false,external:['react','react-dom']})
const mod={exports:{}}
new Function('module','exports','require',result.outputFiles[0].text)(mod,mod.exports,createRequire(import.meta.url))
const {StaffReportCheck,ReportReceipts}=mod.exports
const render=(component,props)=>renderToStaticMarkup(React.createElement(component,props))
const rows=[
  {kind:'day',day:'2026-05-31',end:'2026-05-31',status:'accepted',message:'飞书已受理'},
  {kind:'week',day:'2026-05-25',end:'2026-05-31',status:'unknown',message:'未能确认回执'},
  {kind:'month',day:'2026-05-01',end:'2026-05-31',status:'failed',message:'本次未发出',checked_at:'2026-06-01 09:30'}
]

test('日周月回执按周期展示并突出失败和待核记录',()=>{
 const html=render(ReportReceipts,{rows})
 assert.match(html,/日报 · 2026-05-31</)
 assert.match(html,/周报 · 2026-05-25 至 2026-05-31/)
 assert.match(html,/月报 · 2026-05-01 至 2026-05-31/)
 assert.match(html,/检查于 2026-06-01 09:30/)
 assert.equal(html.match(/ea-alert/g)?.length,2)
})

test('日报卡片和 Excel 回执分别展示，文件失败不影响卡片回执',()=>{
 const html=render(ReportReceipts,{rows:[rows[0],{...rows[0],kind:'excel',status:'failed',message:'文件未发送'}]})
 assert.match(html,/日报 · 2026-05-31<.*飞书已受理/)
 assert.match(html,/日报 Excel 明细 · 2026-05-31<.*文件未发送/)
 assert.equal(html.match(/ea-alert/g)?.length,1)
})

test('管理员可核对员工授权和飞书回执，旧接口兼容',()=>{
 assert.equal(render(StaffReportCheck,{account:{}}),'')
 const account={daily:true,daily_time:'09:45',delivery:{label:'回执待核',reason:'请核对',report_access:true,weekly:true,monthly:true,receipts:rows}}
 const html=render(StaffReportCheck,{account})
 assert.match(html,/飞书推送检查 · 回执待核/)
 assert.match(html,/日报 09:45、周报、月报/)
 assert.match(html,/须由本人到机器人私聊确认收件/)
 assert.match(html,/千川报表权限已开放/)
})
