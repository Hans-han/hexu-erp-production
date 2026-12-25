import test from 'node:test'
import assert from 'node:assert/strict'
import {renewalDraft} from '../src/syncRenewal.js'
import {build} from 'esbuild'
import {createRequire} from 'node:module'
import React from 'react'
import {renderToStaticMarkup} from 'react-dom/server'
import {fileURLToPath} from 'node:url'

const at=Date.parse('2026-12-21T12:32:00+08:00')
const plan={checked_at:'2026-12-21 12:32:00',channels:[
 {channel:'stock',name:'库存',deadline:{state:'soon',until:'2026-12-27 10:00:00',label:'临近截止'}},
 {channel:'retail',name:'参考零售价',deadline:{state:'missing',label:'截止时间未配置'}},
 {channel:'supplier',name:'财务',deadline:{state:'invalid',label:'截止配置有误'}},
 {channel:'jackyun',name:'销售单',resume_at:'2026-12-21 12:30:00',deadline:{state:'expired',label:'已到期'}}
]}
test('输出网页与任务两端的截止时间，零售价按日，其余按北京日终',()=>{
 const {doc}=renewalDraft(plan,['stock','retail'],'2027-01-01',at)
 assert.equal(doc.items[0].task_until,'2027-01-01 23:59:59')
 assert.equal(doc.items[1].web_until,'2027-01-01')
 assert.equal(doc.items[1].previous,null)
 assert.equal(doc.items[0].previous,'2026-12-27 10:00:00')
 assert.equal(renewalDraft(plan,['retail'],'2026-12-21',Date.parse('2026-12-21T16:00:00Z')).doc,undefined)
})
test('重复项、未选、未知、无效日期、倒退和原配置有误不可导出',()=>{
 for(const selection of [[],['stock','stock'],['other'],['supplier']])
  assert.ok(renewalDraft(plan,selection,'2026-12-31',at).error)
 for(const end of ['2026-12-24','2026-02-31','', '2026-12-0x'])
  assert.ok(renewalDraft(plan,['stock'],end,at).error)
})
test('预检页展示未接入、截止异常和续采进度，初始禁止空导出',async()=>{
 const result=await build({entryPoints:[fileURLToPath(new URL('../src/SyncRenewal.jsx',import.meta.url))],
  platform:'node',format:'cjs',bundle:true,write:false,external:['react','react-dom','@tabler/icons-react'],loader:{'.css':'empty'}})
 const mod={exports:{}}
 new Function('module','exports','require',result.outputFiles[0].text)(mod,mod.exports,createRequire(import.meta.url))
 const html=renderToStaticMarkup(React.createElement(mod.exports.default,{plan}))
 const mixed={...plan,channels:plan.channels.map(c=>c.channel==='supplier'?{...c,categories:[{name:'客户余额',state:'失败'},{name:'应付单',state:'可查'}]}:c)}
 const health=renderToStaticMarkup(React.createElement(mod.exports.default,{plan:mixed}))
 assert.match(health,/客户余额未更新。缺失余额不能按零处理/)
 assert.match(health,/应付单 · 可查/)
 assert.doesNotMatch(health,/应付单未更新/)
 for(const label of ['吉客云续采预检','截止时间未配置','已到期','2026-12-21 12:30:00','下载续采预检清单','disabled'])assert.ok(html.includes(label))
})
